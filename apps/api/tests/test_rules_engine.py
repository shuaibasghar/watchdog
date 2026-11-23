from datetime import datetime, timedelta, timezone

import pytest

from app.rules.engine import Sample, evaluate
from app.rules.thresholds import Thresholds

T0 = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)


def make(count: int, **fields) -> list[Sample]:
    """`count` samples, 30 seconds apart, oldest first. Each field is one value or a list."""
    out = []
    for i in range(count):
        values = {k: (v[i] if isinstance(v, list) else v) for k, v in fields.items()}
        out.append(Sample(collected_at=T0 + timedelta(seconds=30 * i), **values))
    return out


def test_no_samples_means_nothing_to_say():
    result = evaluate([])
    assert result.firing == {} and result.clear == set()


# ---- site down

def test_down_after_three_failed_checks_in_a_row():
    result = evaluate(make(3, is_up=False, http_status=None))
    assert result.firing["site_down"].severity == "critical"
    assert result.firing["site_down"].evidence["failed_checks"] == 3


def test_two_failed_checks_are_only_a_blip():
    assert "site_down" not in evaluate(make(2, is_up=False)).firing


def test_an_old_failure_followed_by_a_good_check_is_not_down():
    result = evaluate(make(4, is_up=[False, False, False, True]))
    assert "site_down" not in result.firing and "site_down" in result.clear


def test_checks_that_were_not_measured_do_not_count_as_failures():
    assert "site_down" not in evaluate(make(3, is_up=None)).firing


def test_a_good_check_closes_a_down_incident():
    assert "site_down" in evaluate(make(1, is_up=True)).clear


# ---- slow

def test_slow_when_the_median_reply_is_over_the_limit():
    result = evaluate(make(5, is_up=True, response_time_ms=2000))
    assert result.firing["slow_response"].evidence["median_ms"] == 2000


def test_one_slow_reply_among_fast_ones_is_not_slow():
    assert "slow_response" not in evaluate(make(5, is_up=True, response_time_ms=[100, 100, 9000, 100, 100])).firing


def test_too_few_answers_leave_slow_unchanged():
    result = evaluate(make(2, is_up=True, response_time_ms=5000))
    assert "slow_response" not in result.firing and "slow_response" not in result.clear


def test_slow_has_a_gap_before_it_clears():
    # Over the limit opens, well under closes, and in between nothing changes (no flapping).
    limit = Thresholds().slow_ms
    assert "slow_response" in evaluate(make(5, is_up=True, response_time_ms=limit + 1)).firing
    between = evaluate(make(5, is_up=True, response_time_ms=int(limit * 0.9)))
    assert "slow_response" not in between.firing and "slow_response" not in between.clear
    assert "slow_response" in evaluate(make(5, is_up=True, response_time_ms=int(limit * 0.5))).clear


def test_a_site_that_does_not_answer_is_down_not_slow():
    result = evaluate(make(5, is_up=False, response_time_ms=None))
    assert "slow_response" not in result.firing and "site_down" in result.firing


# ---- cpu, memory, disk

def test_cpu_must_stay_high_for_five_checks():
    assert "high_cpu" in evaluate(make(5, cpu_percent=95)).firing
    assert "high_cpu" not in evaluate(make(5, cpu_percent=[95, 95, 50, 95, 95])).firing
    assert "high_cpu" not in evaluate(make(4, cpu_percent=95)).firing


def test_cpu_incident_closes_only_when_clearly_back_to_normal():
    assert "high_cpu" in evaluate(make(8, cpu_percent=[95] * 5 + [40, 40, 40])).clear
    # 87 is below the 90 limit but inside the 5 point gap: still open.
    hover = evaluate(make(8, cpu_percent=[95] * 5 + [87, 87, 87]))
    assert "high_cpu" not in hover.firing and "high_cpu" not in hover.clear


def test_unreadable_values_are_skipped_not_counted_as_zero():
    # Three unreadable samples in between do not break five high readings.
    result = evaluate(make(8, cpu_percent=[95, 95, None, None, None, 95, 95, 95]))
    assert "high_cpu" in result.firing


def test_memory_uses_its_own_limit():
    assert "high_memory" in evaluate(make(5, ram_percent=93)).firing
    assert "high_memory" not in evaluate(make(5, ram_percent=70)).firing


def test_disk_needs_two_checks_and_a_smaller_gap_to_clear():
    assert "disk_pressure" in evaluate(make(2, disk_percent=92)).firing
    assert "disk_pressure" not in evaluate(make(1, disk_percent=92)).firing
    assert "disk_pressure" in evaluate(make(5, disk_percent=[92, 92, 80, 80, 80])).clear
    assert "disk_pressure" not in evaluate(make(5, disk_percent=[92, 92, 89, 89, 89])).clear


def test_samples_may_arrive_in_any_order():
    shuffled = list(reversed(make(3, is_up=False)))
    assert "site_down" in evaluate(shuffled).firing


def test_limits_can_be_changed():
    strict = Thresholds(cpu_percent=50)
    assert "high_cpu" in evaluate(make(5, cpu_percent=60), strict).firing
    assert "high_cpu" not in evaluate(make(5, cpu_percent=60)).firing


# ---- error spike

def alternating(pattern: str) -> list[Sample]:
    """T = a good check, F = a failed check."""
    return [Sample(collected_at=T0 + timedelta(seconds=30 * i), is_up=(c == "T")) for i, c in enumerate(pattern)]


def test_a_flaky_site_is_an_error_spike_not_a_site_down():
    result = evaluate(alternating("TFTFTTFTFT"))
    assert "error_spike" in result.firing and "site_down" not in result.firing
    assert result.firing["error_spike"].evidence["failed_checks"] == 4


def test_a_site_that_is_simply_down_is_site_down_only():
    result = evaluate(alternating("TTTTTTTFFF"))
    assert "site_down" in result.firing and "error_spike" not in result.firing
    # Even a window full of alternating failures does not add a spike while the last checks all failed.
    assert "error_spike" not in evaluate(alternating("TFTFTFTFFF")).firing


def test_a_site_that_has_just_come_back_is_not_a_spike():
    # Old failures are still in the window, but it is one outage that ended, not a flaky site.
    for pattern in ("FFFFFFFFTT", "TTFFFFFFTT", "FFFFFFTTTT"):
        result = evaluate(alternating(pattern))
        assert "error_spike" not in result.firing, pattern


def test_a_few_failures_are_not_a_spike():
    assert "error_spike" not in evaluate(alternating("TTFTTFTTTT")).firing  # 2 failures
    assert "error_spike" not in evaluate(alternating("TTFTFTTTTT")).firing  # 2 failures


def test_a_spike_needs_a_full_window_of_measured_checks():
    assert "error_spike" not in evaluate(alternating("TFTFTFT")).firing
    unmeasured = [Sample(collected_at=T0 + timedelta(seconds=30 * i), is_up=None) for i in range(10)]
    assert evaluate(unmeasured).firing == {}


def test_a_spike_closes_after_a_clean_stretch_and_not_before():
    assert "error_spike" in evaluate(alternating("FTFTFTTTTTT")).clear
    assert "error_spike" not in evaluate(alternating("FTFTFTFTTT")).clear  # a failure only 4 checks ago


# ---- trend (memory and disk climbing)

def climb(start: float, end: float, count: int = 12, field: str = "ram_percent") -> list[Sample]:
    step = (end - start) / (count - 1)
    return [Sample(collected_at=T0 + timedelta(seconds=30 * i), **{field: start + step * i}) for i in range(count)]


def test_a_steady_leak_is_flagged_while_memory_is_still_below_the_limit():
    result = evaluate(climb(72, 80))  # 8 points in 5.5 minutes
    finding = result.firing["high_memory"]
    assert "rising" in finding.title and finding.evidence["current_percent"] == 80.0
    assert finding.evidence["minutes_to_target"] < 20 and finding.evidence["fit_r2"] > 0.99


def test_a_value_below_the_floor_is_not_a_trend_however_fast_it_climbs():
    assert "high_memory" not in evaluate(climb(40, 60)).firing


def test_a_slow_rise_that_will_take_hours_is_not_flagged_for_memory():
    # 71 to 72.2 in 5.5 minutes: about 0.2 points a minute, so 95% is more than 100 minutes away.
    assert "high_memory" not in evaluate(climb(71, 72.2)).firing


def test_noise_around_a_flat_high_value_is_not_a_trend():
    noisy = [73, 75, 72, 76, 73, 75, 72, 76, 73, 75, 72, 76]
    samples = [Sample(collected_at=T0 + timedelta(seconds=30 * i), ram_percent=v) for i, v in enumerate(noisy)]
    assert evaluate(samples).firing == {}


def test_a_jumpy_series_with_a_slight_upward_drift_is_not_a_clean_trend():
    # Swings of 8 points up and down around a drift of 0.5 a check: the line fits badly (low r squared).
    values = [70, 78, 71, 79, 72, 80, 73, 81, 74, 82, 75, 83]
    samples = [Sample(collected_at=T0 + timedelta(seconds=30 * i), ram_percent=v) for i, v in enumerate(values)]
    assert "high_memory" not in evaluate(samples).firing


def test_a_trend_needs_a_full_window():
    assert "high_memory" not in evaluate(climb(72, 80, count=8)).firing


def test_disk_growth_is_flagged_on_a_longer_horizon():
    assert "disk_pressure" in evaluate(climb(80, 84, field="disk_percent")).firing
    # Flat, and already high, is fine.
    assert evaluate(climb(80, 80, field="disk_percent")).firing == {}


def test_the_over_the_limit_rule_still_wins_when_both_apply():
    result = evaluate(climb(91, 97))
    assert result.firing["high_memory"].title.startswith("Memory above 90%")


def test_an_incident_is_not_closed_in_the_middle_of_a_climb():
    # Not a clean line (so the trend rule does not fire), but still going up and still high.
    wobbly = [72, 72, 73, 72, 74, 73, 75, 74, 76, 75, 77, 76]
    samples = [Sample(collected_at=T0 + timedelta(seconds=30 * i), ram_percent=v) for i, v in enumerate(wobbly)]
    result = evaluate(samples)
    assert "high_memory" not in result.clear


def test_a_plateau_below_the_limit_lets_the_incident_close_once_the_climb_leaves_the_window():
    def at(values):
        return [Sample(collected_at=T0 + timedelta(seconds=30 * i), ram_percent=v) for i, v in enumerate(values)]

    climb_then_flat = [72, 74, 76, 78, 80]
    # Right after the climb it is still inside the 12 check window: not closed yet, not firing either.
    soon = evaluate(at(climb_then_flat + [80] * 7))
    assert "high_memory" not in soon.firing and "high_memory" not in soon.clear
    # Twelve flat checks later the climb is out of the window and the incident can close.
    later = evaluate(at(climb_then_flat + [80] * 12))
    assert "high_memory" not in later.firing and "high_memory" in later.clear


def test_unreadable_memory_values_are_skipped_in_the_trend():
    samples = climb(72, 80)
    holes = [Sample(collected_at=s.collected_at, ram_percent=None if i % 4 == 1 else s.ram_percent) for i, s in enumerate(samples)]
    # 3 of 12 are unreadable: only 9 readings, fewer than the 12 the trend needs.
    assert "high_memory" not in evaluate(holes).firing


def test_the_line_fit():
    from app.rules.engine import _fit

    slope, r2 = _fit([(0, 0), (10, 5), (20, 10), (30, 15)])
    assert slope == pytest.approx(0.5) and r2 == pytest.approx(1.0)
    assert _fit([(0, 5), (10, 5), (20, 5)]) == (0.0, 0.0)  # flat
    assert _fit([(0, 5), (0, 6)]) == (0.0, 0.0)  # no time passes
    _, noisy = _fit([(0, 0), (10, 9), (20, 2), (30, 11), (40, 3)])
    assert 0 <= noisy < 0.9
