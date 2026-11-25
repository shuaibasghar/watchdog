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

    # Error spike: many of the last checks failed, but failures come and go. At least
    # `spike_min_failures` failed and the run switched between good and failed at least
    # `spike_min_transitions` times. A site that is simply down is `site_down`, and one that has
    # just come back (old failures, one change) is not a spike. Closes after a clean stretch.
    spike_window: int = 10
    spike_min_failures: int = 4
    spike_min_transitions: int = 3
    spike_clear_window: int = 5

    # Trend: warn about memory and disk that climb steadily, before they reach the limit.
    # It needs a level that is already high (floor), a clean upward line over `trend_window` checks
    # (r squared at least `trend_min_r2`, so noise does not count), a real rise over that window, and
    # a target that would be reached within `eta_s` seconds at the current speed.
    trend_window: int = 12
    trend_min_r2: float = 0.9
    ram_trend_floor: float = 70
    ram_trend_target: float = 95
    ram_trend_eta_s: float = 20 * 60
    ram_trend_min_rise: float = 1.0
    disk_trend_floor: float = 75
    disk_trend_target: float = 95
    disk_trend_eta_s: float = 6 * 3600
    disk_trend_min_rise: float = 0.5

    # Redundant polling: one path takes most of the requests, at a rate no person browsing would reach. It needs the
    # access log (traffic counts); without it the rule stays silent. The rate is requests per minute to that one path.
    poll_window: int = 4
    poll_min_rate: float = 120
    poll_min_share: float = 0.8
    # Closes when the busiest path is clearly calmer for `poll_clear_window` samples that have traffic.
    poll_clear_rate: float = 60
    poll_clear_share: float = 0.5
    poll_clear_window: int = 3

    # Suspected attack: the whole site's request rate jumps far above its own usual level and stays there, and no single
    # path takes most of it (one path is the polling rule's business). A rush of real visitors looks the same, so the
    # incident only says "suspected". Needs the access log. The usual level is the middle value of the samples before
    # the window (at least `attack_baseline_min_samples` of them, so a site that just started reporting never fires).
    attack_window: int = 4
    attack_min_rate: float = 600  # requests a minute: ten a second, kept up
    attack_ratio: float = 5.0  # times the usual level
    attack_baseline_floor: float = 12  # a near-silent site is treated as having this usual level, not zero
    attack_baseline_min_samples: int = 4
    attack_max_top_share: float = 0.8
    # Closes when the rate has been under this for `attack_clear_window` samples that have request counts.
    attack_clear_rate: float = 300
    attack_clear_window: int = 3

    # Certificate expiry: warns this many days before, is critical this many days before (or once expired), and closes
    # only when the new certificate has more than `ssl_clear_days` left (a renewal gives 60 or 90).
    ssl_warn_days: int = 14
    ssl_critical_days: int = 3
    ssl_clear_days: int = 21

    # Domain expiry (days before the registry date): a warning, critical close to the date, closes only after a renewal.
    domain_warn_days: int = 30
    domain_critical_days: int = 7
    domain_clear_days: int = 45

    # A monitored container or process that is not running for this long is a crash (a restart that takes a few seconds is not).
    service_down_after_sec: int = 60

    # No sample for this long means the collector (or the server) went quiet.
    silent_after_sec: int = 120


DEFAULT_THRESHOLDS = Thresholds()
