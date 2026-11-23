from datetime import datetime, timedelta, timezone

import pytest

from app.site_state import collector_age_seconds, derive_site_state

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)


def status(age_s=20, **over):
    return {"is_up": True, "updated_at": (NOW - timedelta(seconds=age_s)).isoformat(), **over}


def state(*, site="active", row="default", incidents=(), now=NOW):
    return derive_site_state(
        site_status=site, status_row=status() if row == "default" else row, open_incident_types=incidents, now=now
    )


@pytest.mark.parametrize("site_status", ["pending_verification", "suspended", ""])
def test_a_site_that_is_not_active_is_unverified(site_status):
    assert state(site=site_status) == "unverified"


def test_a_site_that_never_reported_is_unknown():
    assert state(row=None) == "unknown"
    assert state(row={"is_up": True}) == "unknown"  # no updated_at either


def test_a_silent_collector_is_unknown_even_with_a_down_incident_open():
    assert state(row=status(age_s=300), incidents=["site_down"]) == "unknown"


def test_the_collector_is_still_online_at_exactly_the_limit():
    assert state(row=status(age_s=120)) == "up"
    assert state(row=status(age_s=121)) == "unknown"


def test_incidents_decide_down_and_degraded_and_down_wins():
    assert state(incidents=["site_down"]) == "down"
    assert state(incidents=["slow_response"]) == "degraded"
    assert state(incidents=["slow_response", "site_down"]) == "down"


def test_other_incidents_do_not_change_the_state():
    assert state(incidents=["high_cpu", "disk_pressure", "error_spike"]) == "up"


def test_one_failed_check_is_not_down_yet():
    assert state(row=status(is_up=False)) == "up"


def test_an_unmeasured_check_is_unknown():
    assert state(row=status(is_up=None)) == "unknown"


def test_collector_age():
    assert collector_age_seconds(None, NOW) is None
    assert collector_age_seconds({}, NOW) is None
    assert collector_age_seconds(status(age_s=45), NOW) == 45
    # A collector clock that is ahead of ours never gives a negative age.
    assert collector_age_seconds({"updated_at": (NOW + timedelta(seconds=30)).isoformat()}, NOW) == 0
