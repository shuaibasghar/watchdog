"""Suspected attack: the whole site is suddenly far busier than usual, over many pages."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app.rules.engine import Sample, evaluate
from app.rules.store import SAMPLE_HISTORY, run_rules
from app.rules.thresholds import Thresholds

from tests.fakes import FakeDB
from tests.test_rules_engine import T0

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def series(rates, *, shares=0.1, seconds=30, **fields):
    """One sample per rate (requests a minute), 30 seconds apart. `shares` is the busiest path's share of the requests."""
    out = []
    for i, rate in enumerate(rates):
        share = shares[i] if isinstance(shares, list) else shares
        requests = None if rate is None else round(rate * seconds / 60)
        out.append(
            Sample(
                collected_at=T0 + timedelta(seconds=30 * i),
                requests=requests, request_seconds=None if rate is None else seconds,
                top_path="/x" if rate is not None else None, top_path_requests=None if rate is None else round(requests * share),
                **{"is_up": True, "response_time_ms": 200, **fields},
            )
        )
    return out


def usual(n=8, rate=30):
    return [rate] * n


def fired(samples, **t):
    return evaluate(samples, Thresholds(**t)).firing.get("suspected_attack")


def test_a_jump_far_above_the_usual_level_that_is_kept_up_opens_an_incident_with_its_numbers():
    f = fired(series(usual() + [1500] * 4))
    assert f is not None and f.severity == "warning"
    assert f.evidence["requests_per_minute"] == 1500 and f.evidence["usual_per_minute"] == 30 and f.evidence["times_usual"] == 50.0
    assert f.evidence["busiest_path_share"] == 0.1 and f.evidence["site_answering"] is True
    assert "1500 requests a minute" in f.title and "50 times the usual" in f.title and "attack or a rush of visitors" in f.title


def test_three_busy_samples_are_not_enough_and_one_quiet_one_in_the_window_stops_it():
    assert fired(series(usual() + [1500] * 3)) is None
    assert fired(series(usual() + [1500, 1500, 100, 1500])) is None


def test_the_rate_must_reach_the_absolute_floor_however_big_the_jump():
    assert fired(series(usual() + [598] * 4)) is None  # 20 times the usual but a small number
    assert fired(series(usual() + [600] * 4)) is not None


def test_the_jump_must_be_five_times_the_usual_level_however_big_the_number():
    assert fired(series(usual(rate=200) + [998] * 4)) is None  # busy site, only 5x less a bit
    assert fired(series(usual(rate=200) + [1000] * 4)) is not None
    assert fired(series(usual(rate=2000) + [3000] * 4)) is None  # already a big site: a 50% rise is not a flood


def test_a_nearly_silent_site_counts_as_having_a_small_usual_level_not_zero():
    assert fired(series(usual(rate=0) + [700] * 4)) is not None
    assert fired(series(usual(rate=0) + [100] * 4)) is None  # under the floor
    f = fired(series(usual(rate=1) + [1200] * 4))
    assert f.evidence["usual_per_minute"] == 12 and f.evidence["times_usual"] == 100.0


def test_a_slow_climb_over_many_minutes_is_busy_not_a_flood():
    climb = [600 * (1 + 0.02 * i) for i in range(16)]
    assert fired(series(climb)) is None


def test_traffic_on_one_path_is_not_this_rule():
    assert fired(series(usual() + [1500] * 4, shares=0.8)) is None
    assert fired(series(usual() + [1500] * 4, shares=0.79)) is not None
    assert fired(series(usual() + [1500] * 4, shares=0.95)) is None  # the polling rule's evidence shows the rate


def test_it_needs_a_usual_level_to_compare_with():
    assert fired(series([1500] * 4)) is None
    assert fired(series([30] * 3 + [1500] * 4)) is None  # only three samples before: not enough
    assert fired(series([30] * 4 + [1500] * 4)) is not None


def test_the_usual_level_is_the_middle_value_so_one_earlier_burst_does_not_hide_a_flood():
    # the mean of the earlier samples is 276, so 5 times it is 1380 and a 1200 flood would be missed; the middle value is 30
    assert fired(series([30, 30, 30, 2000, 30, 30, 30, 30] + [1200] * 4)) is not None


def test_samples_without_request_counts_are_skipped_and_none_at_all_means_silence():
    assert fired(series(usual() + [None, 1500, 1500, None, 1500, 1500])) is not None
    r = evaluate(series([None] * 14))
    assert "suspected_attack" not in r.firing and "suspected_attack" not in r.clear


@pytest.mark.parametrize("bad", [dict(request_seconds=0), dict(request_seconds=None), dict(requests=None), dict(requests=0)])
def test_missing_or_zero_parts_never_fire_and_never_divide_by_zero(bad):
    samples = [Sample(**{**s.__dict__, **bad}) for s in series(usual() + [1500] * 4)]
    assert fired(samples) is None


def test_the_severity_is_critical_when_the_site_is_struggling_under_it():
    assert fired(series(usual() + [1500] * 4)).severity == "warning"
    assert fired(series(usual() + [1500] * 4, response_time_ms=1500)).severity == "critical"
    assert fired(series(usual() + [1500] * 4, response_time_ms=1499)).severity == "warning"
    down = series(usual() + [1500] * 4)
    down[-1] = Sample(**{**down[-1].__dict__, "is_up": False, "response_time_ms": None})
    f = fired(down)
    assert f.severity == "critical" and f.evidence["site_answering"] is False


def test_it_stays_open_while_the_flood_goes_on_even_after_it_has_become_the_usual_level():
    r = evaluate(series(usual(4) + [1500] * 14))  # the 12 samples before the window are the flood itself
    assert "suspected_attack" not in r.firing and "suspected_attack" not in r.clear


def test_three_calm_samples_close_it_and_two_do_not():
    assert "suspected_attack" in evaluate(series([1500] * 8 + [200] * 3)).clear
    assert "suspected_attack" not in evaluate(series([1500] * 8 + [200] * 2)).clear
    r = evaluate(series([1500] * 8 + [200, 200, 300]))  # 300 is not under 300
    assert "suspected_attack" not in r.clear


def test_a_site_without_an_access_log_is_never_closed_by_this_rule():
    assert "suspected_attack" not in evaluate(series([None] * 6)).clear


def test_the_polling_and_attack_rules_never_fire_together_on_the_same_samples():
    for share in (0.05, 0.5, 0.79, 0.8, 0.9):
        r = evaluate(series(usual() + [1500] * 4, shares=share))
        assert not ({"suspected_attack", "redundant_polling"} <= set(r.firing)), share


def test_the_history_is_long_enough_for_the_window_and_a_baseline_and_for_every_older_rule():
    t = Thresholds()
    assert SAMPLE_HISTORY >= t.attack_window + t.attack_baseline_min_samples + 4
    assert SAMPLE_HISTORY >= max(t.trend_window, t.sustained_window, t.spike_window, t.slow_window)


def test_rows_from_the_database_open_then_close_the_incident():
    db = FakeDB()
    t0 = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)

    def add(i, rate):
        requests = round(rate / 2)
        db.rows("metrics").append(
            {
                "site_id": str(SITE), "tenant_id": str(TENANT), "collected_at": (t0 + timedelta(seconds=30 * i)).isoformat(), "is_up": True,
                "response_time_ms": 200, "requests": requests, "request_seconds": 30, "top_path": "/x", "top_path_requests": max(1, requests // 10),
            }
        )

    for i in range(8):
        add(i, 30)
    run_rules(db, TENANT, SITE)
    assert [r for r in db.rows("incidents") if r["type"] == "suspected_attack"] == []
    for i in range(8, 12):
        add(i, 1500)
        run_rules(db, TENANT, SITE)
    [row] = [r for r in db.rows("incidents") if r["type"] == "suspected_attack"]
    assert row["status"] == "open" and row["severity"] == "warning" and row["evidence"]["requests_per_minute"] == 1500
    for i in range(12, 15):
        add(i, 40)
        run_rules(db, TENANT, SITE)
    assert [r["status"] for r in db.rows("incidents") if r["type"] == "suspected_attack"] == ["resolved"]


def test_noisy_ordinary_traffic_never_opens_an_incident_at_any_size():
    import random

    rng = random.Random(7)
    for scale in (5, 50, 200, 700, 2000, 8000):
        for _ in range(40):
            rates = [max(0, scale * (1 + rng.gauss(0, 0.35))) for _ in range(40)]
            samples = series(rates, shares=[rng.uniform(0.1, 0.6) for _ in rates])
            for end in range(8, len(samples) + 1):  # every moment, as the rules run after each sample
                assert "suspected_attack" not in evaluate(samples[max(0, end - 16):end]).firing, (scale, end)


def test_a_real_flood_is_found_whatever_size_the_site_is():
    import random

    rng = random.Random(11)
    for usual_rate in (3, 30, 120, 400, 1500):
        for _ in range(20):
            before = [max(0, usual_rate * (1 + rng.gauss(0, 0.25))) for _ in range(10)]
            flood = [max(800, usual_rate * 8) * rng.uniform(0.9, 1.15) for _ in range(4)]
            assert fired(series(before + flood, shares=0.1)) is not None, usual_rate
