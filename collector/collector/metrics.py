import time
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class SystemMetrics:
    """Server-level measurements. A value is None when the platform cannot report it."""

    cpu_percent: float
    cpu_steal_percent: float | None
    cpu_iowait_percent: float | None
    ram_percent: float
    disk_percent: float | None


# Set once the CPU counters have been started (see prime()).
_primed = False


def prime() -> None:
    """Start the CPU counters. Call once at startup.

    psutil measures CPU usage as the change since the previous call, so the very first
    call has nothing to compare with and returns a meaningless 0. Priming it at startup
    means each later sample covers the time since the previous sample (the collect interval).
    """
    global _primed
    psutil.cpu_percent(interval=None)
    psutil.cpu_times_percent(interval=None)
    _primed = True


def _percent(value: float) -> float:
    """Round to 1 decimal and clamp to 0..100.

    Rounding and the kernel's integer tick counters can push a value slightly outside the
    range (for example 100.1). The API rejects anything outside 0..100, so one odd reading
    would otherwise make the whole sample fail.
    """
    return round(min(100.0, max(0.0, value)), 1)


def collect_system_metrics(disk_path: str = "/") -> SystemMetrics:
    """Read CPU, CPU steal, CPU iowait, RAM and disk usage as percentages.

    disk_path is the filesystem to measure. Inside a container "/" is the container's own
    filesystem; to report the host disk, mount the host path read-only and pass that path.
    Inside a container the CPU and RAM numbers are still those of the whole host.
    """
    if not _primed:
        # Safety net if the caller forgot prime(): without it the first reading is a
        # meaningless 0, so start the counters and let them run briefly.
        prime()
        time.sleep(1)

    # Averaged over the time since the previous call (see prime()). Does not block.
    cpu_percent = psutil.cpu_percent(interval=None)

    # Both fields come from the same call. They exist only on Linux; elsewhere the attribute
    # is missing, so we report None instead of a fake 0.
    #   steal  : time the hypervisor gave our CPU to another VM (shared-CPU VPS, noisy
    #            neighbour). A slow site here is not our own fault.
    #   iowait : time the CPU sat idle waiting for the disk. High iowait with low cpu_percent
    #            means the slowness is disk-bound, not CPU-bound.
    cpu_times = psutil.cpu_times_percent(interval=None)
    steal = getattr(cpu_times, "steal", None)
    iowait = getattr(cpu_times, "iowait", None)

    # The disk path can be missing or unreadable (bad mount, permissions). One bad path
    # must not stop CPU and RAM from being reported.
    try:
        disk_percent = _percent(psutil.disk_usage(disk_path).percent)
    except OSError:
        disk_percent = None

    return SystemMetrics(
        cpu_percent=_percent(cpu_percent),
        cpu_steal_percent=_percent(steal) if steal is not None else None,
        cpu_iowait_percent=_percent(iowait) if iowait is not None else None,
        ram_percent=_percent(psutil.virtual_memory().percent),
        disk_percent=disk_percent,
    )
