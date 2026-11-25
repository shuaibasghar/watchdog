"""Why a site check failed: stored with the sample and on the live status row, never able to cost a sample."""

import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
from app import ingest as ingest_module
from app.deps import CurrentSite, get_current_site
from app.main import app
from app.schemas import ERROR_KINDS, MetricsIn
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
MIGRATION = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0025_site_check_error_kind.sql").read_text(encoding="utf-8")


@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def body(**extra):
    return {"collected_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), **extra}


@pytest.mark.parametrize("kind", sorted(ERROR_KINDS))
def test_every_known_kind_is_stored_on_the_sample_and_the_status(client, kind):
    api, db = client
    assert api.post("/ingest", json=body(is_up=False, error_kind=kind)).status_code == 200
    assert db.rows("metrics")[0]["error_kind"] == kind
    assert db.rows("site_status")[0]["error_kind"] == kind


def test_an_answer_has_no_kind_and_clears_the_old_one(client):
    api, db = client
    api.post("/ingest", json={**body(is_up=False, error_kind="timeout"), "collected_at": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()})
    api.post("/ingest", json=body(is_up=True, http_status=200))
    assert db.rows("site_status")[0]["error_kind"] is None


@pytest.mark.parametrize("odd", ["quantum", "", "x" * 5000, "timeout; drop table metrics", "ТАЙМАУТ"])
def test_a_word_from_the_future_becomes_other_and_the_sample_is_kept(client, odd):
    api, db = client
    assert api.post("/ingest", json=body(is_up=False, error_kind=odd)).status_code == 200
    assert db.rows("metrics")[0]["error_kind"] == "other"


@pytest.mark.parametrize("bad", [123, ["timeout"], {"a": 1}])
def test_a_value_that_is_not_text_is_refused(client, bad):
    api, _ = client
    assert api.post("/ingest", json=body(is_up=False, error_kind=bad)).status_code == 422


def test_unknown_check_is_stored_as_unknown_not_down(client):
    api, db = client
    api.post("/ingest", json=body(is_up=None, error_kind="bad_url"))
    assert db.rows("site_status")[0]["is_up"] is None


def test_the_schema_default_is_none():
    assert MetricsIn(collected_at=datetime.now(timezone.utc)).error_kind is None


def test_the_database_allows_exactly_the_words_the_api_does():
    assert all(f"'{k}'" in MIGRATION for k in ERROR_KINDS)
    assert MIGRATION.count("add column error_kind") == 2  # metrics and site_status
