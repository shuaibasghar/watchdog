from dataclasses import dataclass


@dataclass(frozen=True)
class Thresholds:
    """The limits the rule engine checks a site against.

    These are the defaults. Per-tenant values (the Settings screen) will be loaded into the
    same class later, so the engine itself never needs to change.

    Windows are counted in samples, not minutes, because the collector interval is set by the
    user: 5 samples is about 2.5 minutes at the default of 30 seconds.
    """

    # A site is down after this many checks in a row failed. One failed check is often a blip.
    down_after: int = 3

    # Slow: the median reply time of the last `slow_window` answered checks is above the limit.
    slow_ms: int = 1500
    slow_window: int = 5
    slow_min_samples: int = 3

    # CPU, memory and disk are only flagged when they stay above the limit for a few samples.
    cpu_percent: float = 90
    ram_percent: float = 90
    disk_percent: float = 90
    sustained_window: int = 5
    disk_window: int = 2

    # An incident closes only when the value is clearly back to normal, so a value that
    # hovers around the limit does not open and close incidents all day.
    clear_margin: float = 5
    disk_clear_margin: float = 3
    clear_window: int = 3
    # Slow response clears when the median is below this share of the limit.
    clear_ratio: float = 0.8

    # No sample for this long means the collector (or the server) went quiet.
    silent_after_sec: int = 120


DEFAULT_THRESHOLDS = Thresholds()
