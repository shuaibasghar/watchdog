from datetime import datetime, timedelta, timezone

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
