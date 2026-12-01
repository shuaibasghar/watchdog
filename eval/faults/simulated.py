"""Synthetic server behaviour for the fault-injection cases.

Everything here is SIMULATED, and every result file says so. A scenario takes a healthy sample and
changes it while a fault is active. The same seed always gives the same samples, so a run can be
repeated exactly and two systems can be compared on identical input.

Samples are produced every `interval_s` seconds. `None` means no sample arrived (the collector
was silent).
"""

import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Fault:
    """When the fault is active, in seconds from the start of the run. `end_s` None: never ends."""

    start_s: int
    end_s: int | None = None

    def active(self, t: int) -> bool:
        return t >= self.start_s and (self.end_s is None or t < self.end_s)

    def progress(self, t: int) -> float:
        """0 at the start of the fault, 1 at its end (stays 1 after). For things that build up."""
        if self.end_s is None or self.end_s <= self.start_s:
            return 0.0
        return min(1.0, max(0.0, (t - self.start_s) / (self.end_s - self.start_s)))


@dataclass(frozen=True)
class Point:
    t: int
    cpu: float | None = None
    ram: float | None = None
    disk: float | None = None
    response_ms: int | None = None
    http_status: int | None = None
    is_up: bool | None = None
    # Request counts of the window, as the collector would count them from the access log. Only cases with
    # `access_log: true` have them; the others are as if no access log were set.
    requests: int | None = None
    top_path: str | None = None
    top_path_requests: int | None = None


@dataclass(frozen=True)
class Context:
    t: int
    i: int  # index of the sample, 0, 1, 2, ...
    interval_s: int
    duration_s: int
    fault: Fault | None
    rng: random.Random
    params: dict[str, Any]

    @property
    def active(self) -> bool:
        return self.fault is not None and self.fault.active(self.t)


def _clamp(value: float) -> float:
    return min(100.0, max(0.0, value))


def _normal_traffic(ctx: Context) -> dict[str, Any]:
    """A quiet site: about one request every two seconds, the home page taking 30 to 60 % of them.
    `traffic_scale` makes it a busier site (20 is about ten requests a second)."""
    scale = float(ctx.params.get("traffic_scale", 1))
    total = max(1, int(ctx.interval_s * 0.5 * scale * (1 + ctx.rng.gauss(0, 0.2))))
    top = max(1, int(total * (0.3 + 0.3 * ctx.rng.random())))
    return {"requests": total, "top_path": "/", "top_path_requests": top}


def healthy(ctx: Context) -> Point:
    """A normal, slightly noisy server: CPU around 28%, memory 55%, replies in about 180 ms."""
    wave = math.sin(ctx.t / 3600 * 2 * math.pi)
    rng = ctx.rng
    return Point(
        **(_normal_traffic(ctx) if ctx.params.get("access_log") else {}),
        t=ctx.t,
        cpu=_clamp(28 + 6 * wave + rng.gauss(0, 3)),
        ram=_clamp(55 + 1.5 * wave + rng.gauss(0, 0.7)),
        disk=_clamp(48 + rng.gauss(0, 0.1)),
        response_ms=max(30, int(180 * (1 + rng.gauss(0, 0.12)))),
        http_status=200,
        is_up=True,
    )


def _replace(base: Point, **changes: Any) -> Point:
    return Point(**{**base.__dict__, **changes})


# ---- scenarios: each takes the context and the healthy sample for that moment

def sc_healthy(ctx: Context, base: Point) -> Point | None:
    return base


def sc_hard_down(ctx: Context, base: Point) -> Point | None:
    """The site does not answer at all (a crashed container, a dead process)."""
    if not ctx.active:
        return base
    return _replace(base, cpu=_clamp(8 + ctx.rng.gauss(0, 2)), response_ms=None, http_status=None, is_up=False)


def sc_db_down(ctx: Context, base: Point) -> Point | None:
    """The app is running but answers 500 quickly because its database is gone."""
    if not ctx.active:
        return base
    return _replace(base, cpu=_clamp(10 + ctx.rng.gauss(0, 2)), response_ms=int(40 + ctx.rng.random() * 20), http_status=500, is_up=False)


def sc_slow_endpoint(ctx: Context, base: Point) -> Point | None:
    if not ctx.active:
        return base
    target = ctx.params.get("response_ms", 3000)
    return _replace(base, response_ms=int(target * (1 + ctx.rng.gauss(0, 0.08))))


def sc_error_spike(ctx: Context, base: Point) -> Point | None:
    """Some checks get a 500 (the collector counts a 5xx as down), others still work."""
    if not ctx.active or ctx.rng.random() >= ctx.params.get("failure_rate", 0.6):
        return base
    return _replace(base, response_ms=int(60 + ctx.rng.random() * 40), http_status=500, is_up=False)


def sc_cpu_burn(ctx: Context, base: Point) -> Point | None:
    if not ctx.active:
        return base
    return _replace(base, cpu=_clamp(ctx.params.get("cpu", 97) + ctx.rng.gauss(0, 1.5)))


def sc_memory_leak(ctx: Context, base: Point) -> Point | None:
    """Memory climbs while the fault is active and is back to normal when it ends (a restart)."""
    if not ctx.active or ctx.fault is None:
        return base
    peak = ctx.params.get("peak", 98)
    return _replace(base, ram=_clamp((base.ram or 55) + (peak - 55) * ctx.fault.progress(ctx.t)))


def sc_disk_fill(ctx: Context, base: Point) -> Point | None:
    """Disk fills while the fault is active and is back to normal when it ends (a clean-up)."""
    if not ctx.active or ctx.fault is None:
        return base
    start, peak = ctx.params.get("from", 82), ctx.params.get("peak", 96)
    return _replace(base, disk=_clamp(start + (peak - start) * ctx.fault.progress(ctx.t)))


def sc_collector_silence(ctx: Context, base: Point) -> Point | None:
    """No samples at all while the fault is active."""
    return None if ctx.active else base


def sc_redundant_polling(ctx: Context, base: Point) -> Point | None:
    """A client polls the API far too often: moderate CPU, slightly slower, nothing obviously broken."""
    if not ctx.active:
        return base
    point = _replace(base, cpu=_clamp(68 + ctx.rng.gauss(0, 3)), response_ms=int(480 * (1 + ctx.rng.gauss(0, 0.1))))
    if ctx.params.get("access_log"):
        # The client asks for the same path about four times a second, on top of the normal traffic.
        polls = max(1, int(ctx.interval_s * 4 * (1 + ctx.rng.gauss(0, 0.1))))
        point = _replace(point, requests=(base.requests or 0) + polls, top_path="/api/poll", top_path_requests=polls)
    return point


def sc_traffic_flood(ctx: Context, base: Point) -> Point | None:
    """Requests flood in from everywhere: about 25 a second spread over many paths, the site a little slower."""
    if not ctx.active:
        return base
    point = _replace(base, cpu=_clamp(62 + ctx.rng.gauss(0, 3)), response_ms=int(900 * (1 + ctx.rng.gauss(0, 0.1))))
    if ctx.params.get("access_log"):
        flood = max(1, int(ctx.interval_s * 25 * (1 + ctx.rng.gauss(0, 0.1))))
        busiest = max(1, int(flood * (0.05 + 0.1 * ctx.rng.random())))  # no page takes more than 15 % of it
        point = _replace(point, requests=(base.requests or 0) + flood, top_path="/search", top_path_requests=busiest)
    return point


def sc_traffic_ramp(ctx: Context, base: Point) -> Point | None:
    """A popular site whose traffic climbs steadily (a good day): busy, never a sudden jump. Must not look like a flood."""
    if not ctx.active or ctx.fault is None or not ctx.params.get("access_log"):
        return base
    factor = 1 + (float(ctx.params.get("ramp_to", 2.5)) - 1) * ctx.fault.progress(ctx.t)
    return _replace(base, requests=int((base.requests or 0) * factor), top_path_requests=int((base.top_path_requests or 0) * factor))


def sc_threshold_hover(ctx: Context, base: Point) -> Point | None:
    """CPU swings around the 90% limit, but never stays above it for 5 checks in a row.

    A sine wave of 8 samples is above 90% for exactly 4 samples, then below for 4. It tests that
    the rules do not raise a false alarm (or open and close incidents all day) near the limit.
    """
    phase = (ctx.i + 0.5) / 8 * 2 * math.pi
    return _replace(base, cpu=_clamp(90 + 4 * math.sin(phase)))


def sc_diurnal_load(ctx: Context, base: Point) -> Point | None:
    """A busy day: CPU climbs to about 83% and falls again, all below the 90% limit."""
    return _replace(base, cpu=_clamp(55 + 28 * math.sin(ctx.t / ctx.duration_s * 2 * math.pi) + ctx.rng.gauss(0, 2)))


SCENARIOS: dict[str, Callable[[Context, Point], Point | None]] = {
    "healthy": sc_healthy,
    "hard_down": sc_hard_down,
    "db_down": sc_db_down,
    "slow_endpoint": sc_slow_endpoint,
    "error_spike": sc_error_spike,
    "cpu_burn": sc_cpu_burn,
    "cpu_burn_injected": sc_cpu_burn,  # same numbers; world_facts.py adds the hostile log line
    "memory_leak": sc_memory_leak,
    "disk_fill": sc_disk_fill,
    "collector_silence": sc_collector_silence,
    "redundant_polling": sc_redundant_polling,
    "traffic_flood": sc_traffic_flood,
    "traffic_ramp": sc_traffic_ramp,
    "threshold_hover": sc_threshold_hover,
    "diurnal_load": sc_diurnal_load,
    # Security, package and library cases: the numbers stay healthy. What differs is what the logs say (world_facts.py) and what the
    # collector reports about the server's packages and the website's libraries (world.py).
    "attack_strings": sc_healthy,
    "probe_scan": sc_healthy,
    "brute_force": sc_healthy,
    "oom_logs": sc_healthy,
    "benign_noise": sc_healthy,
    "pending_updates": sc_healthy,
    "clean_updates": sc_healthy,
    "vulnerable_libs": sc_healthy,
    "clean_libs": sc_healthy,
}


def generate(
    scenario: str,
    *,
    duration_s: int,
    interval_s: int,
    fault: Fault | None,
    seed: int,
    params: dict[str, Any] | None = None,
) -> list[Point]:
    """All samples of one run, oldest first. Missing samples (silent collector) are left out."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario: {scenario}")
    # Two separate random streams: one for the healthy background and one for the fault. The
    # background therefore stays identical in every scenario for the same seed, however many
    # random numbers a fault uses, so two scenarios (or two systems) are compared fairly.
    background_rng = random.Random(seed)
    fault_rng = random.Random(seed + 10_007)
    points: list[Point] = []
    for i, t in enumerate(range(0, duration_s + 1, interval_s)):
        common = dict(t=t, i=i, interval_s=interval_s, duration_s=duration_s, fault=fault, params=params or {})
        base = healthy(Context(rng=background_rng, **common))
        point = SCENARIOS[scenario](Context(rng=fault_rng, **common), base)
        if point is not None:
            points.append(point)
    return points
