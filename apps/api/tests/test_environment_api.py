"""What the collector found on the server: checked strictly, stored on the site of the token, never able to cost a sample."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app import ingest as ingest_module
from app.deps import CurrentSite, get_current_site
from app.environment_store import MAX_HINTS, clean_environment
from app.main import app
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, SITE, OTHER_TENANT, OTHER_SITE = (uuid.uuid4() for _ in range(4))
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
GOOD = {"docker": True, "pm2": False, "monitored_containers": 2, "pm2_processes": 0, "proxy": "caddy", "hints": ["A hint."]}


def test_a_good_report_is_kept_with_the_time_it_was_seen():
    assert clean_environment(GOOD, NOW) == {**GOOD, "seen_at": NOW.isoformat()}


@pytest.mark.parametrize("bad", [None, "x", 5, [], [GOOD], {}, {"docker": True}])
def test_anything_that_is_not_a_full_report_is_dropped(bad):
    assert clean_environment(bad) is None


@pytest.mark.parametrize(
    "change",
    [
        {"docker": "yes"}, {"docker": 1}, {"docker": None}, {"pm2": "false"}, {"monitored_containers": -1}, {"monitored_containers": 10_001},
        {"monitored_containers": "2"}, {"monitored_containers": True}, {"monitored_containers": 1.5}, {"pm2_processes": None}, {"proxy": "apache"},
        {"proxy": ""}, {"proxy": None}, {"proxy": ["caddy"]}, {"hints": "a hint"}, {"hints": [5]}, {"hints": [None]}, {"hints": ["x"] * (MAX_HINTS + 1)}, {"hints": {"a": 1}},
    ],
)
def test_one_wrong_field_means_nothing_is_stored(change):
    assert clean_environment({**GOOD, **change}) is None


def test_extra_fields_are_ignored_and_a_missing_hints_list_is_empty():
    cleaned = clean_environment({**GOOD, "ip": "203.0.113.5", "path": "/srv/x"})
    assert "ip" not in cleaned and "path" not in cleaned
    assert clean_environment({k: v for k, v in GOOD.items() if k != "hints"})["hints"] == []


def test_hint_text_is_cleaned_again_and_cut():
    cleaned = clean_environment({**GOOD, "hints": ["token=abc123def456ghi mail me@x.com " + "y" * 500, "  ", "line\nbreak"]})
    assert all("abc123def456ghi" not in h and "me@x.com" not in h and len(h) <= 200 and "\n" not in h for h in cleaned["hints"])
    assert len(cleaned["hints"]) == 2  # the blank one is dropped


# ---- through /ingest

@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    for sid, tenant in ((SITE, TENANT), (OTHER_SITE, OTHER_TENANT)):
        db.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "status": "active", "settings": {}})
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def body(minutes_ago=1, **extra):
    return {"collected_at": (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat(), "is_up": True, **extra}


def env_of(db, site=SITE):
    return next(s for s in db.rows("sites") if s["id"] == str(site)).get("environment")


def test_the_report_is_stored_on_the_site_of_the_token_and_nowhere_else(client):
    api, db = client
    assert api.post("/ingest", json=body(environment=GOOD)).status_code == 200
    stored = env_of(db)
    assert stored["proxy"] == "caddy" and stored["docker"] is True and stored["monitored_containers"] == 2
    assert env_of(db, OTHER_SITE) is None
    assert "environment" not in db.rows("metrics")[0]


def test_a_newer_report_replaces_the_old_one(client):
    api, db = client
    api.post("/ingest", json=body(2, environment=GOOD))
    api.post("/ingest", json=body(1, environment={**GOOD, "proxy": "nginx", "docker": False}))
    assert env_of(db)["proxy"] == "nginx" and env_of(db)["docker"] is False


@pytest.mark.parametrize("bad", ["x", 5, {"proxy": "apache"}, {**GOOD, "docker": "yes"}, [GOOD]])
def test_a_bad_report_never_costs_the_sample_and_stores_nothing(client, bad):
    api, db = client
    assert api.post("/ingest", json=body(environment=bad)).status_code == 200
    assert env_of(db) is None and len(db.rows("metrics")) == 1


def test_a_sample_without_a_report_leaves_the_old_one(client):
    api, db = client
    api.post("/ingest", json=body(2, environment=GOOD))
    api.post("/ingest", json=body(1))
    assert env_of(db)["proxy"] == "caddy"


def test_a_resent_sample_does_not_write_the_report_again(client):
    api, db = client
    payload = body(environment=GOOD)
    api.post("/ingest", json=payload)
    db.rows("sites")[0]["environment"] = {"changed": "by something else"}
    api.post("/ingest", json=payload)  # the same sample again
    assert env_of(db) == {"changed": "by something else"}


def test_a_failure_while_storing_does_not_fail_the_request(client, monkeypatch):
    api, db = client

    def boom(*a, **k):
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(ingest_module, "store_environment", boom)
    assert api.post("/ingest", json=body(environment=GOOD)).status_code == 200 and len(db.rows("metrics")) == 1


def test_the_real_collector_report_is_accepted_as_it_is_sent():
    """The contract: what collector/detect.py produces is exactly what the API keeps."""
    from collector.detect import Probe, detect

    class Docker:
        def list_monitored(self):
            return ["web"]

    report = detect(Docker(), None, Probe(), lambda path: False)
    cleaned = clean_environment(report, NOW)
    assert cleaned is not None and cleaned["docker"] is True and cleaned["monitored_containers"] == 1 and cleaned["proxy"] == "none"


def test_the_migration_adds_the_column():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0032_site_environment.sql").read_text(encoding="utf-8")
    assert "add column environment jsonb" in sql


def test_another_site_of_the_same_account_is_not_touched(client):
    api, db = client
    sibling = uuid.uuid4()
    db.rows("sites").append({"id": str(sibling), "tenant_id": str(TENANT), "status": "active", "settings": {}})
    api.post("/ingest", json=body(environment=GOOD))
    assert env_of(db)["proxy"] == "caddy" and env_of(db, sibling) is None
