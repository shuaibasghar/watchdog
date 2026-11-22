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
    _slow_response(ordered, thresholds, result)
    _sustained(
        ordered, thresholds, result,
        type_="high_cpu", label="CPU", get=lambda s: s.cpu_percent,
        limit=thresholds.cpu_percent, window=thresholds.sustained_window, margin=thresholds.clear_margin,
    )
    _sustained(
        ordered, thresholds, result,
        type_="high_memory", label="Memory", get=lambda s: s.ram_percent,
        limit=thresholds.ram_percent, window=thresholds.sustained_window, margin=thresholds.clear_margin,
    )
    _sustained(
        ordered, thresholds, result,
        type_="disk_pressure", label="Disk", get=lambda s: s.disk_percent,
        limit=thresholds.disk_percent, window=thresholds.disk_window, margin=thresholds.disk_clear_margin,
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
    # A sample where the value could not be read is skipped instead of counted as zero.
    values = [v for v in (get(s) for s in samples) if v is not None][-window:]
    if len(values) < window:
        return
    if all(v > limit for v in values):
        result.firing[type_] = Finding(
            type=type_,
            severity="warning",
            title=f"{label} above {limit:g}% for {window} checks in a row",
            evidence={"limit_percent": limit, "values_percent": [round(v, 1) for v in values]},
        )
    elif all(v < limit - margin for v in values[-t.clear_window:]):
        result.clear.add(type_)
