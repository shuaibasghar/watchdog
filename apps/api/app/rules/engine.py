"""The rule engine: turns the latest samples of one site into incident findings.

No LLM and no database here, only plain functions, so every rule can be tested with a list of
samples. The engine says which problems are present (`firing`) and which are clearly gone
(`clear`). A problem in neither set is left as it is: there was not enough data, or the value
sits between the open and the close limit.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Literal

from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds

Severity = Literal["critical", "warning"]


@dataclass(frozen=True)
class Sample:
    """The part of a metrics row the rules look at."""

    collected_at: datetime
    cpu_percent: float | None = None
    ram_percent: float | None = None
    disk_percent: float | None = None
    response_time_ms: int | None = None
    http_status: int | None = None
    is_up: bool | None = None
    # Traffic of the window this sample covers (from the access log); None when the collector has no access log.
    requests: int | None = None
    request_seconds: int | None = None
    top_path: str | None = None
    top_path_requests: int | None = None
    # Days left on the TLS certificate, repeated by the collector with every sample (-1 = expired); None when unknown.
    ssl_days_left: int | None = None

    def top_rate_per_min(self) -> float | None:
        """Requests per minute to the busiest path, or None without traffic data."""
        if self.top_path_requests is None or not self.request_seconds:
            return None
        return self.top_path_requests * 60 / self.request_seconds

    def top_share(self) -> float | None:
        if self.top_path_requests is None or not self.requests:
            return None
        return self.top_path_requests / self.requests

    def total_rate_per_min(self) -> float | None:
        """Requests per minute of the whole site, or None without request counts."""
        if self.requests is None or not self.request_seconds:
            return None
        return self.requests * 60 / self.request_seconds


@dataclass(frozen=True)
class Finding:
    type: str
    severity: Severity
    title: str
    # The numbers behind the finding. Stored on the incident, and read by the agent later.
    evidence: dict


@dataclass
class Evaluation:
    firing: dict[str, Finding] = field(default_factory=dict)
    clear: set[str] = field(default_factory=set)


def evaluate(samples: Sequence[Sample], thresholds: Thresholds = DEFAULT_THRESHOLDS) -> Evaluation:
    """Check samples (oldest first) against every rule."""
    result = Evaluation()
    ordered = sorted(samples, key=lambda s: s.collected_at)
    if not ordered:
        return result

    _site_down(ordered, thresholds, result)
    _error_spike(ordered, thresholds, result)
    _slow_response(ordered, thresholds, result)
    _redundant_polling(ordered, thresholds, result)
    _suspected_attack(ordered, thresholds, result)
    _ssl_expiry(ordered, thresholds, result)
    _sustained(
        ordered, thresholds, result,
        type_="high_cpu", label="CPU", get=lambda s: s.cpu_percent,
        limit=thresholds.cpu_percent, window=thresholds.sustained_window, margin=thresholds.clear_margin,
    )
    _resource(
        ordered, thresholds, result,
        type_="high_memory", label="Memory", get=lambda s: s.ram_percent,
        limit=thresholds.ram_percent, window=thresholds.sustained_window, margin=thresholds.clear_margin,
        trend=Trend(thresholds.ram_trend_floor, thresholds.ram_trend_target, thresholds.ram_trend_eta_s, thresholds.ram_trend_min_rise),
    )
    _resource(
        ordered, thresholds, result,
        type_="disk_pressure", label="Disk", get=lambda s: s.disk_percent,
        limit=thresholds.disk_percent, window=thresholds.disk_window, margin=thresholds.disk_clear_margin,
        trend=Trend(thresholds.disk_trend_floor, thresholds.disk_trend_target, thresholds.disk_trend_eta_s, thresholds.disk_trend_min_rise),
    )
    return result


def _site_down(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    recent = samples[-t.down_after:]
    if len(recent) == t.down_after and all(s.is_up is False for s in recent):
        result.firing["site_down"] = Finding(
            type="site_down",
            severity="critical",
            title=f"Site is not answering ({t.down_after} checks in a row failed)",
            evidence={"failed_checks": t.down_after, "last_http_status": recent[-1].http_status},
        )
    elif samples[-1].is_up is True:
        # One good answer is enough to say the site is back.
        result.clear.add("site_down")


def _error_spike(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    """Many checks fail, but the site is not simply down: failures come and go.

    Alternating failures (at least `spike_min_transitions` changes between good and failed) tell a
    flaky site from one that was down for a while and has just come back, whose window is still full
    of old failures. A site whose last checks all failed is `site_down`, not a spike.
    """
    if "site_down" in result.firing:
        return
    window = [s.is_up for s in samples[-t.spike_window:] if s.is_up is not None]
    if len(window) < t.spike_window:
        return
    failures = sum(1 for up in window if up is False)
    changes = sum(1 for a, b in zip(window, window[1:], strict=False) if a != b)
    if failures >= t.spike_min_failures and changes >= t.spike_min_transitions:
        result.firing["error_spike"] = Finding(
            type="error_spike",
            severity="warning",
            title=f"{failures} of the last {len(window)} checks failed",
            evidence={"failed_checks": failures, "window_checks": len(window), "changes": changes},
        )
    elif not any(up is False for up in window[-t.spike_clear_window:]):
        result.clear.add("error_spike")


def _suspected_attack(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    """The whole site is suddenly far busier than usual, over many pages. It may be an attack or a rush of visitors, so the
    incident says "suspected". Samples without request counts are skipped, so a site without an access log never fires or
    clears this. A flood on ONE path (a share of `attack_max_top_share` or more) is left to the polling rule."""
    counted = [s for s in samples if s.total_rate_per_min() is not None]
    window, before = counted[-t.attack_window:], counted[:-t.attack_window]
    if len(window) == t.attack_window and len(before) >= t.attack_baseline_min_samples:
        usual = max(median(s.total_rate_per_min() for s in before), t.attack_baseline_floor)
        rates = [s.total_rate_per_min() for s in window]
        spread = all((s.top_share() or 0) < t.attack_max_top_share for s in window)
        if spread and all(r >= t.attack_min_rate and r >= usual * t.attack_ratio for r in rates):
            last = window[-1]
            struggling = last.is_up is False or (last.response_time_ms is not None and last.response_time_ms >= t.slow_ms)
            rate, times = round(min(rates)), min(rates) / usual
            result.firing["suspected_attack"] = Finding(
                type="suspected_attack",
                severity="critical" if struggling else "warning",
                title=f"Traffic jumped to about {rate} requests a minute, {times:.0f} times the usual, spread over many pages "
                "(an attack or a rush of visitors)",
                evidence={
                    "requests_per_minute": rate, "usual_per_minute": round(usual), "times_usual": round(times, 1),
                    "busiest_path_share": round(max(s.top_share() or 0 for s in window), 2),
                    "site_answering": last.is_up, "last_reply_ms": last.response_time_ms,
                },
            )
            return
    calm = counted[-t.attack_clear_window:]
    if len(calm) == t.attack_clear_window and all(s.total_rate_per_min() < t.attack_clear_rate for s in calm):
        result.clear.add("suspected_attack")


def _ssl_expiry(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    """The certificate is about to expire (or has). Uses the newest sample that knows; none that knows means silence."""
    known = [s.ssl_days_left for s in samples if s.ssl_days_left is not None]
    if not known:
        return
    days = known[-1]
    if days <= t.ssl_warn_days:
        expired = days < 0
        result.firing["ssl_expiry"] = Finding(
            type="ssl_expiry",
            severity="critical" if days <= t.ssl_critical_days else "warning",
            title="The SSL certificate has expired" if expired else f"The SSL certificate expires in {days} day{'s' if days != 1 else ''}",
            evidence={"days_left": days, "expired": expired, "warn_days": t.ssl_warn_days},
        )
    elif days > t.ssl_clear_days:
        result.clear.add("ssl_expiry")


def _redundant_polling(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    """One path is requested far too often: the same path in every one of the last `poll_window` samples, at a high rate,
    and it takes most of the requests. Samples without traffic data are skipped, so a site without an access log never
    fires or clears this."""
    with_traffic = [s for s in samples if s.top_rate_per_min() is not None and s.top_path]
    recent = with_traffic[-t.poll_window:]
    if len(recent) == t.poll_window and len({s.top_path for s in recent}) == 1 and all(
        s.top_rate_per_min() >= t.poll_min_rate and (s.top_share() or 0) >= t.poll_min_share for s in recent
    ):
        rate = round(min(s.top_rate_per_min() for s in recent))
        share = min(s.top_share() or 0 for s in recent)
        result.firing["redundant_polling"] = Finding(
            type="redundant_polling",
            severity="warning",
            title=f"{recent[-1].top_path} is requested about {rate} times a minute ({round(share * 100)}% of all requests)",
            evidence={
                "path": recent[-1].top_path, "requests_per_minute": rate, "share_of_requests": round(share, 2),
                "limit_per_minute": t.poll_min_rate, "checks": t.poll_window,
            },
        )
        return
    calm = with_traffic[-t.poll_clear_window:]
    if len(calm) == t.poll_clear_window and all(
        (s.top_rate_per_min() or 0) < t.poll_clear_rate or (s.top_share() or 0) < t.poll_clear_share for s in calm
    ):
        result.clear.add("redundant_polling")


def _slow_response(samples: Sequence[Sample], t: Thresholds, result: Evaluation) -> None:
    # Only checks that got an answer count; a site that does not answer is "down", not "slow".
    times = [s.response_time_ms for s in samples[-t.slow_window:] if s.is_up and s.response_time_ms is not None]
    if len(times) < t.slow_min_samples:
        return
    middle = median(times)
    if middle > t.slow_ms:
        result.firing["slow_response"] = Finding(
            type="slow_response",
            severity="warning",
            title=f"Site is slow (median reply {round(middle)} ms, limit {t.slow_ms} ms)",
            evidence={"median_ms": round(middle), "limit_ms": t.slow_ms, "values_ms": times},
        )
    elif middle < t.slow_ms * t.clear_ratio:
        result.clear.add("slow_response")


@dataclass(frozen=True)
class Trend:
    """When a value that is still under its limit is climbing towards trouble."""

    floor: float  # ignore trends below this level
    target: float  # the level that would be a problem
    eta_s: float  # warn when the target is this close at the current speed
    min_rise: float  # the value must have risen at least this much over the window


def _fit(points: Sequence[tuple[float, float]]) -> tuple[float, float]:
    """Least squares line through (seconds, value): the slope per second and r squared (0 to 1)."""
    n = len(points)
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    syy = sum((y - my) ** 2 for _, y in points)
    sxy = sum((x - mx) * (y - my) for x, y in points)
    if sxx == 0 or syy == 0:
        return 0.0, 0.0
    return sxy / sxx, (sxy * sxy) / (sxx * syy)


def _readings(samples: Sequence[Sample], get: Callable[[Sample], float | None], window: int) -> list[tuple[Sample, float]]:
    """The newest `window` samples whose value could be read (an unreadable one is skipped, not zero)."""
    return [(s, v) for s in samples if (v := get(s)) is not None][-window:]


def _sustained(
    samples: Sequence[Sample],
    t: Thresholds,
    result: Evaluation,
    *,
    type_: str,
    label: str,
    get: Callable[[Sample], float | None],
    limit: float,
    window: int,
    margin: float,
) -> None:
    finding, clear = _over_limit(samples, t, type_=type_, label=label, get=get, limit=limit, window=window, margin=margin)
    if finding:
        result.firing[type_] = finding
    elif clear:
        result.clear.add(type_)


def _over_limit(
    samples: Sequence[Sample],
    t: Thresholds,
    *,
    type_: str,
    label: str,
    get: Callable[[Sample], float | None],
    limit: float,
    window: int,
    margin: float,
) -> tuple[Finding | None, bool]:
    """Above the limit for `window` checks in a row opens; well below it for a few checks closes."""
    values = [v for _, v in _readings(samples, get, window)]
    if len(values) < window:
        return None, False
    if all(v > limit for v in values):
        finding = Finding(
            type=type_,
            severity="warning",
            title=f"{label} above {limit:g}% for {window} checks in a row",
            evidence={"limit_percent": limit, "values_percent": [round(v, 1) for v in values]},
        )
        return finding, False
    return None, all(v < limit - margin for v in values[-t.clear_window:])


def _resource(
    samples: Sequence[Sample],
    t: Thresholds,
    result: Evaluation,
    *,
    type_: str,
    label: str,
    get: Callable[[Sample], float | None],
    limit: float,
    window: int,
    margin: float,
    trend: Trend,
) -> None:
    """Memory and disk: over the limit, or climbing so fast that the limit will soon be passed.

    A leak is worth knowing about while there is still time to act, not after memory is at 90%.
    The trend rule needs a clean upward line (not noise), a level that is already high, and a
    target that would be reached soon at the current speed.
    """
    over, over_clear = _over_limit(samples, t, type_=type_, label=label, get=get, limit=limit, window=window, margin=margin)

    readings = _readings(samples, get, t.trend_window)
    rising_fast: Finding | None = None
    still_rising = False
    if len(readings) == t.trend_window:
        points = [(s.collected_at.timestamp(), v) for s, v in readings]
        slope, r2 = _fit(points)
        current = points[-1][1]
        rise = slope * (points[-1][0] - points[0][0])
        climbing = slope > 0 and rise >= trend.min_rise
        # Still climbing, even if not cleanly: do not close an incident in the middle of a climb.
        still_rising = climbing and current >= trend.floor
        if still_rising and r2 >= t.trend_min_r2:
            eta = 0.0 if current >= trend.target else (trend.target - current) / slope
            if eta <= trend.eta_s:
                rising_fast = Finding(
                    type=type_,
                    severity="warning",
                    title=f"{label} is rising {slope * 60:.2f} points a minute and will reach {trend.target:g}% in about {max(1, round(eta / 60))} minutes",
                    evidence={
                        "current_percent": round(current, 1),
                        "points_per_minute": round(slope * 60, 3),
                        "minutes_to_target": round(eta / 60, 1),
                        "target_percent": trend.target,
                        "fit_r2": round(r2, 3),
                    },
                )

    finding = over or rising_fast
    if finding:
        result.firing[type_] = finding
    elif over_clear and not still_rising:
        result.clear.add(type_)
