import uuid
from datetime import datetime, timedelta, timezone

from app.rules.engine import Evaluation, Finding
from app.rules.silence import check_silent_collectors
from app.rules.store import apply_evaluation, open_incident, run_rules
from postgrest.exceptions import APIError

from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)


def finding(type_="site_down") -> Finding:
    return Finding(type=type_, severity="critical", title="Site is not answering", evidence={"failed_checks": 3})


def add_samples(db: FakeDB, count: int, *, start: int = 0, **fields):
    for i in range(start, start + count):
        db.rows("metrics").append(
            {"site_id": str(SITE), "tenant_id": str(TENANT), "collected_at": (NOW + timedelta(seconds=30 * i)).isoformat(), **fields}
        )


def incidents(db: FakeDB, type_: str | None = None, status: str | None = None):
    return [r for r in db.rows("incidents") if (type_ is None or r["type"] == type_) and (status is None or r["status"] == status)]


def test_a_firing_problem_opens_one_incident_with_its_evidence():
    db = FakeDB()
    apply_evaluation(db, TENANT, SITE, Evaluation(firing={"site_down": finding()}))
    [row] = incidents(db)
    assert row["type"] == "site_down" and row["severity"] == "critical" and row["status"] == "open"
    assert row["evidence"] == {"failed_checks": 3} and row["tenant_id"] == str(TENANT)


def test_the_same_problem_twice_is_still_one_incident():
    db = FakeDB()
    for _ in range(3):
        apply_evaluation(db, TENANT, SITE, Evaluation(firing={"site_down": finding()}))
    assert len(incidents(db)) == 1


def test_losing_a_race_to_open_the_same_incident_is_not_an_error():
    db = FakeDB()
    assert open_incident(db, TENANT, SITE, finding()) is True
    # The second one hits the database rule "one unresolved incident per type per site".
    assert open_incident(db, TENANT, SITE, finding()) is False
    assert len(incidents(db)) == 1


def test_other_database_errors_are_not_hidden():
    db = FakeDB()
    db.fail_inserts["incidents"] = APIError({"code": "42501", "message": "permission denied"})
    try:
        open_incident(db, TENANT, SITE, finding())
    except APIError as exc:
        assert exc.code == "42501"
    else:
        raise AssertionError("the error was swallowed")


def test_a_cleared_problem_closes_only_its_own_incident():
    db = FakeDB()
    apply_evaluation(db, TENANT, SITE, Evaluation(firing={"site_down": finding(), "high_cpu": finding("high_cpu")}))
    apply_evaluation(db, TENANT, SITE, Evaluation(clear={"site_down"}))
    assert incidents(db, "site_down")[0]["status"] == "resolved" and incidents(db, "site_down")[0]["resolved_at"]
    assert incidents(db, "high_cpu")[0]["status"] == "open"


def test_clearing_something_that_is_not_open_does_nothing():
    db = FakeDB()
    apply_evaluation(db, TENANT, SITE, Evaluation(clear={"site_down"}))
    assert incidents(db) == []


def test_a_resolved_problem_can_open_a_new_incident_later():
    db = FakeDB()
    apply_evaluation(db, TENANT, SITE, Evaluation(firing={"site_down": finding()}))
    apply_evaluation(db, TENANT, SITE, Evaluation(clear={"site_down"}))
    apply_evaluation(db, TENANT, SITE, Evaluation(firing={"site_down": finding()}))
    assert len(incidents(db, "site_down")) == 2 and len(incidents(db, status="open")) == 1


def test_run_rules_opens_then_closes_a_down_incident_from_stored_samples():
    db = FakeDB()
    add_samples(db, 3, is_up=False)
    run_rules(db, TENANT, SITE)
    assert len(incidents(db, "site_down", "open")) == 1

    add_samples(db, 1, start=3, is_up=True, response_time_ms=150)
    run_rules(db, TENANT, SITE)
    assert incidents(db, "site_down")[0]["status"] == "resolved"


def test_run_rules_only_reads_the_newest_samples_of_this_site():
    db = FakeDB()
    add_samples(db, 3, is_up=False)
    other = uuid.uuid4()
    db.rows("metrics").append({"site_id": str(other), "tenant_id": str(TENANT), "collected_at": (NOW + timedelta(minutes=5)).isoformat(), "is_up": True})
    run_rules(db, TENANT, SITE)
    assert len(incidents(db, "site_down")) == 1


def test_a_new_sample_ends_a_collector_offline_incident():
    db = FakeDB()
    db.rows("incidents").append({"id": "x", "site_id": str(SITE), "tenant_id": str(TENANT), "type": "collector_offline", "status": "open"})
    add_samples(db, 1, is_up=True, response_time_ms=100)
    run_rules(db, TENANT, SITE)
    assert incidents(db, "collector_offline")[0]["status"] == "resolved"


# ---- silent collectors

def silent_setup(*, minutes_ago: float, site_status: str = "active"):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "status": site_status})
    db.rows("site_status").append({"site_id": str(SITE), "tenant_id": str(TENANT), "updated_at": (NOW - timedelta(minutes=minutes_ago)).isoformat()})
    return db


def test_a_collector_silent_for_over_two_minutes_opens_an_incident():
    db = silent_setup(minutes_ago=5)
    assert check_silent_collectors(db, NOW) == 1
    [row] = incidents(db, "collector_offline")
    assert row["severity"] == "warning" and row["tenant_id"] == str(TENANT)


def test_a_recent_collector_is_left_alone():
    assert check_silent_collectors(silent_setup(minutes_ago=1), NOW) == 0


def test_the_silence_check_does_not_open_the_same_incident_again():
    db = silent_setup(minutes_ago=5)
    assert check_silent_collectors(db, NOW) == 1
    assert check_silent_collectors(db, NOW + timedelta(seconds=30)) == 0
    assert len(incidents(db, "collector_offline")) == 1


def test_a_site_that_is_not_active_is_not_expected_to_report():
    assert check_silent_collectors(silent_setup(minutes_ago=60, site_status="suspended"), NOW) == 0


def test_a_site_that_never_reported_is_not_flagged():
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "status": "active"})
    assert check_silent_collectors(db, NOW) == 0


def test_the_silence_check_survives_a_lost_race():
    db = silent_setup(minutes_ago=5)
    db.fail_inserts["incidents"] = APIError({"code": "23505", "message": "dup"})
    assert check_silent_collectors(db, NOW) == 0


def test_the_traffic_columns_reach_the_rules():
    from app.rules.store import SAMPLE_COLUMNS

    for column in ("requests", "request_seconds", "top_path", "top_path_requests"):
        assert column in SAMPLE_COLUMNS.split(",")


def test_polling_rows_from_the_database_open_and_then_close_the_incident():
    db = FakeDB()
    add_samples(db, 4, is_up=True, requests=110, request_seconds=30, top_path="/api/poll", top_path_requests=100)
    run_rules(db, TENANT, SITE)
    [row] = incidents(db, "redundant_polling", "open")
    assert row["evidence"]["path"] == "/api/poll" and row["severity"] == "warning"
    add_samples(db, 3, start=4, is_up=True, requests=12, request_seconds=30, top_path="/", top_path_requests=3)
    run_rules(db, TENANT, SITE)
    assert incidents(db, "redundant_polling", "open") == [] and len(incidents(db, "redundant_polling", "resolved")) == 1


def test_migration_0027_allows_the_new_type_and_keeps_the_old_ones():
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0027_incident_type_redundant_polling.sql").read_text(encoding="utf-8")
    old = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0020_incident_types_and_severity.sql").read_text(encoding="utf-8")
    import re

    old_types = set(re.findall(r"'(\w+)'", old.split("add column severity")[0]))
    new_types = set(re.findall(r"'(\w+)'", sql))
    assert new_types == old_types | {"redundant_polling"}


def test_a_paused_collector_is_not_expected_to_report():
    db = silent_setup(minutes_ago=60)
    db.rows("sites")[0]["settings"] = {"collector_paused": True}
    assert check_silent_collectors(db, NOW) == 0


# ---- an open attack incident takes in new kinds of attack

def test_an_open_attack_incident_grows_with_each_new_kind_and_alerts_only_for_new_kinds(monkeypatch):
    from app.rules import store
    from app.rules.security import evaluate_security

    sent = []
    monkeypatch.setattr(store, "notify_in_background", lambda db, tenant, site, f: sent.append(f.title))
    now = datetime(2026, 12, 6, 17, 30, tzinfo=timezone.utc)

    def line(kind, times):
        return {"occurred_at": (now - timedelta(minutes=1)).isoformat(), "path": f"/{kind}", "http_status": 200, "level": "warning",
                "message": f"GET /{kind} returned 200 [attack: {kind}] (x{times})"}

    db = FakeDB()
    apply_evaluation(db, TENANT, SITE, evaluate_security([line("xss", 96)], now))
    apply_evaluation(db, TENANT, SITE, evaluate_security([line("path_traversal", 45), line("scanner", 181)], now))
    apply_evaluation(db, TENANT, SITE, evaluate_security([line("scanner", 50)], now))  # more of the same: no new alert
    [row] = incidents(db, "security_probe")
    assert row["evidence"]["kinds"] == {"xss": 96, "path_traversal": 45, "scanner": 181}
    assert "XSS" in row["title"] and "path traversal" in row["title"] and "scanner" in row["title"] and row["severity"] == "critical"
    assert len(sent) == 2 and "path traversal" in sent[1]
    assert len(row["evidence"]["examples"]) == 3  # one example of every kind
