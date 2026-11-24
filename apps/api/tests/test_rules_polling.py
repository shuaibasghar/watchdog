"""Redundant polling: one path takes most of the requests at a rate no visitor reaches."""

import pytest
from app.rules.engine import evaluate
from app.rules.thresholds import Thresholds

from tests.test_rules_engine import make


def traffic(count, path="/api/poll", top=100, total=110, seconds=30, **kw):
    """top=100 in 30 s is 200 a minute, 91 % of 110."""
    return make(count, top_path=path, top_path_requests=top, requests=total, request_seconds=seconds, **kw)


def fires(samples, **t):
    return "redundant_polling" in evaluate(samples, Thresholds(**t)).firing


def cleared(samples):
    return "redundant_polling" in evaluate(samples).clear


def test_four_busy_samples_of_one_path_open_the_incident_with_its_numbers():
    f = evaluate(traffic(4)).firing["redundant_polling"]
    assert f.severity == "warning" and f.evidence["path"] == "/api/poll"
    assert f.evidence["requests_per_minute"] == 200 and f.evidence["share_of_requests"] == 0.91
    assert "/api/poll" in f.title and "200" in f.title


def test_three_samples_are_not_enough():
    assert not fires(traffic(3))


def test_exactly_at_the_limits_it_fires_and_just_under_it_does_not():
    assert fires(traffic(4, top=60, total=75))  # 120 a minute, 80 %
    assert not fires(traffic(4, top=59, total=75))  # 118 a minute
    assert not fires(traffic(4, top=60, total=76))  # 78.9 %


def test_a_busy_site_with_many_paths_is_not_polling():
    assert not fires(traffic(4, top=100, total=1000))


def test_the_path_must_be_the_same_in_every_sample():
    paths = ["/a", "/a", "/b", "/b"]
    assert not fires(make(4, top_path=paths, top_path_requests=100, requests=110, request_seconds=30))


def test_one_calm_sample_in_the_window_stops_it_firing():
    top = [100, 100, 5, 100]
    assert not fires(make(4, top_path="/p", top_path_requests=top, requests=[110, 110, 10, 110], request_seconds=30))


def test_the_rate_uses_the_window_length_not_the_number_of_samples():
    assert fires(traffic(4, top=100, total=110, seconds=30))
    assert not fires(traffic(4, top=100, total=110, seconds=120))  # the same count over 2 minutes is 50 a minute


def test_without_traffic_data_it_never_fires_or_clears():
    r = evaluate(make(6, is_up=True))
    assert "redundant_polling" not in r.firing and "redundant_polling" not in r.clear


@pytest.mark.parametrize("bad", [dict(request_seconds=0), dict(request_seconds=None), dict(top_path_requests=None), dict(requests=0), dict(top_path=None)])
def test_missing_or_zero_parts_never_fire_and_never_divide_by_zero(bad):
    s = traffic(4)
    s = [type(x)(**{**x.__dict__, **bad}) for x in s]
    assert not fires(s)


def test_samples_without_traffic_in_between_are_skipped():
    good = traffic(4)
    mixed = [good[0], make(1, is_up=True)[0].__class__(collected_at=good[0].collected_at.replace(second=45)), *good[1:]]
    assert fires(mixed)


def test_it_stays_open_in_the_gap_between_the_open_and_the_close_limits():
    r = evaluate(traffic(3, top=45, total=50))  # 90 a minute, 90 %: below the open rate, above the close rate
    assert "redundant_polling" not in r.firing and "redundant_polling" not in r.clear


def test_three_calm_samples_close_it_by_rate_or_by_share():
    assert cleared(traffic(3, top=10, total=12))  # 20 a minute
    assert cleared(traffic(3, top=100, total=300))  # 200 a minute but only a third of the requests
    assert not cleared(traffic(2, top=10, total=12))


def test_a_silent_site_does_not_close_it():
    assert not cleared(make(5, is_up=True))


def test_polling_and_a_down_site_can_both_be_reported():
    r = evaluate(traffic(4, is_up=False))
    assert {"site_down", "redundant_polling"} <= set(r.firing)
