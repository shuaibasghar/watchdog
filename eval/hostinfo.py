"""What the machine running an experiment was doing meanwhile: its CPU steal.

On a shared virtual server (a VPS) the hypervisor sometimes takes CPU time away from the machine: the "steal" time.
When that happens the reply times and the seconds of a run get worse for a reason that has nothing to do with the system
being measured. So every experiment writes down the steal it saw, and a result with a lot of it can be read with care.

Linux only (it reads /proc/stat). Anywhere else the answer is "not available", never a made-up zero.
"""

import os
import platform
from collections.abc import Callable
from typing import Any

PROC_STAT = "/proc/stat"


def read_cpu_times(path: str = PROC_STAT) -> tuple[int, int] | None:
    """(steal, total) in clock ticks since boot, from the first `cpu` line, or None when it cannot be read."""
    try:
        with open(path, encoding="utf-8") as f:
            first = f.readline()
    except OSError:
        return None
    parts = first.split()
    if not parts or parts[0] != "cpu" or len(parts) < 9:
        return None
    try:
        # user nice system idle iowait irq softirq steal: guest time is already inside user, so it is not added again.
        values = [int(v) for v in parts[1:9]]
    except ValueError:
        return None
    return values[7], sum(values)


def host_description() -> dict[str, Any]:
    return {"platform": platform.system() or "unknown", "cpus": os.cpu_count()}


class CpuSteal:
    """Start it before the experiment, ask `stop()` after it."""

    def __init__(self, reader: Callable[[], tuple[int, int] | None] = read_cpu_times):
        self._reader = reader
        self._start = reader()

    def stop(self) -> dict[str, Any]:
        """The steal as a share of all CPU time during the experiment. `cpu_steal_percent` is None when it is not known."""
        end = self._reader()
        info: dict[str, Any] = {**host_description(), "cpu_steal_percent": None, "cpu_steal_available": False}
        if self._start is None or end is None:
            return info
        steal, total = end[0] - self._start[0], end[1] - self._start[1]
        if total <= 0 or steal < 0:
            return info  # the counters went backwards (a reboot) or no time passed
        info.update(cpu_steal_percent=round(100 * steal / total, 3), cpu_steal_available=True)
        return info
