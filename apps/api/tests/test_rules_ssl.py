"""Certificate expiry: warn two weeks before, critical at three days or once expired, close after a renewal."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app import ingest as ingest_module
from app.deps import CurrentSite, get_current_site
from app.main import app
from app.rules.engine import evaluate
from app.rules.store import run_rules
from fastapi.testclient import TestClient

from tests.fakes import FakeDB
from tests.test_rules_engine import make

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def fired(days):
    return evaluate(make(3, ssl_days_left=days)).firing.get("ssl_expiry")


def test_far_from_expiry_there_is_nothing_to_say():
    r = evaluate(make(3, ssl_days_left=60))
    assert "ssl_expiry" not in r.firing and "ssl_expiry" in r.clear


@pytest.mark.parametrize("days,severity", [(14, "warning"), (10, "warning"), (4, "warning"), (3, "critical"), (1, "critical"), (0, "critical"), (-1, "critical")])
def test_the_incident_and_its_severity_by_days_left(days, severity):
    f = fired(days)
    assert f is not None and f.severity == severity and f.evidence["days_left"] == days


def test_fifteen_days_is_still_fine():
    assert fired(15) is None


def test_the_title_says_what_is_wrong():
    assert fired(1).title == "The SSL certificate expires in 1 day"
    assert fired(9).title == "The SSL certificate expires in 9 days"
    assert fired(-1).title == "The SSL certificate has expired" and fired(-1).evidence["expired"] is True
    assert fired(0).title == "The SSL certificate expires in 0 days"


def test_between_the_open_and_the_close_limit_it_neither_opens_nor_closes():
    for days in (15, 18, 21):
        r = evaluate(make(3, ssl_days_left=days))
        assert "ssl_expiry" not in r.firing and "ssl_expiry" not in r.clear, days
    assert "ssl_expiry" in evaluate(make(3, ssl_days_left=22)).clear


def test_a_renewal_closes_it():
    r = evaluate(make(4, ssl_days_left=[2, 2, 89, 89]))
    assert "ssl_expiry" not in r.firing and "ssl_expiry" in r.clear


def test_the_newest_sample_that_knows_decides():
    r = evaluate(make(4, ssl_days_left=[5, 5, None, None]))
    assert r.firing["ssl_expiry"].evidence["days_left"] == 5  # samples that do not know are skipped


def test_a_site_without_a_certificate_check_never_fires_or_clears():
    r = evaluate(make(5, is_up=True))
    assert "ssl_expiry" not in r.firing and "ssl_expiry" not in r.clear


def test_rows_from_the_database_open_then_close_the_incident():
    db = FakeDB()
    t0 = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)

    def add(i, days):
        db.rows("metrics").append(
            {"site_id": str(SITE), "tenant_id": str(TENANT), "collected_at": (t0 + timedelta(seconds=30 * i)).isoformat(), "is_up": True, "ssl_days_left": days}
        )

    add(0, 9)
    run_rules(db, TENANT, SITE)
    [row] = [r for r in db.rows("incidents") if r["type"] == "ssl_expiry"]
    assert row["status"] == "open" and row["severity"] == "warning" and row["evidence"]["days_left"] == 9
    add(1, 89)
    run_rules(db, TENANT, SITE)
    assert [r["status"] for r in db.rows("incidents") if r["type"] == "ssl_expiry"] == ["resolved"]


# ---- what the collector may send

@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def body(**extra):
    return {"collected_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), "is_up": True, **extra}


@pytest.mark.parametrize("sent,stored", [(30, 30), (0, 0), (-1, -1), (3650, 3650), (None, None), (-2, None), (3651, None), (10**12, None)])
def test_the_days_are_stored_or_dropped_never_an_error(client, sent, stored):
    api, db = client
    assert api.post("/ingest", json=body(ssl_days_left=sent)).status_code == 200
    assert db.rows("metrics")[0]["ssl_days_left"] == stored


@pytest.mark.parametrize("bad", ["soon", [1], {"a": 1}, 1.5])
def test_a_value_that_is_not_a_whole_number_is_refused(client, bad):
    api, _ = client
    assert api.post("/ingest", json=body(ssl_days_left=bad)).status_code == 422


def test_the_database_column_allows_what_the_api_keeps():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0028_metrics_ssl_days_left.sql").read_text(encoding="utf-8")
    assert "add column ssl_days_left integer" in sql and "between -1 and 3650" in sql
