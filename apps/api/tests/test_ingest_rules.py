import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import ingest as ingest_module
from app.deps import CurrentSite, get_current_site
from app.main import app
from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def sample(minutes_ago: float, **fields) -> dict:
    when = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {"collected_at": when.isoformat(), **fields}


def client_with(db: FakeDB) -> TestClient:
    ingest_module.get_supabase = lambda: db
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_three_failed_samples_open_a_site_down_incident():
    db = FakeDB()
    client = client_with(db)
    for minutes_ago in (3, 2, 1):
        assert client.post("/ingest", json=sample(minutes_ago, is_up=False)).status_code == 200
    [incident] = [r for r in db.rows("incidents") if r["type"] == "site_down"]
    assert incident["status"] == "open" and incident["site_id"] == str(SITE)


def test_a_good_sample_afterwards_closes_it():
    db = FakeDB()
    client = client_with(db)
    for minutes_ago in (4, 3, 2):
        client.post("/ingest", json=sample(minutes_ago, is_up=False))
    client.post("/ingest", json=sample(1, is_up=True, response_time_ms=120, http_status=200))
    assert [r["status"] for r in db.rows("incidents") if r["type"] == "site_down"] == ["resolved"]


def test_a_resent_sample_does_not_run_the_rules_again():
    db = FakeDB()
    client = client_with(db)
    body = sample(1, is_up=False)
    client.post("/ingest", json=body)
    calls = []
    original = ingest_module.run_rules
    ingest_module.run_rules = lambda *a, **k: calls.append(1)
    try:
        assert client.post("/ingest", json=body).status_code == 200
    finally:
        ingest_module.run_rules = original
    assert calls == []


def test_a_rule_engine_failure_never_fails_the_collector_request():
    db = FakeDB()
    client = client_with(db)

    def broken(*_a, **_k):
        raise RuntimeError("rules exploded")

    original = ingest_module.run_rules
    ingest_module.run_rules = broken
    try:
        response = client.post("/ingest", json=sample(1, is_up=True))
    finally:
        ingest_module.run_rules = original
    assert response.status_code == 200
    # The sample itself was still stored.
    assert len(db.rows("metrics")) == 1
