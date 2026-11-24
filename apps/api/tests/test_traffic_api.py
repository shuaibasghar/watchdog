"""Traffic counts from the collector: stored as columns of the sample, and a bad value is dropped, never an error."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app import ingest as ingest_module
from app.deps import CurrentSite, get_current_site
from app.main import app
from app.traffic_store import MAX_REQUESTS, traffic_columns
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()
GOOD = {"requests": 120, "seconds": 30, "top_path": "/api/poll", "top_path_requests": 100}
MIGRATION = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0026_metrics_traffic.sql").read_text(encoding="utf-8")


@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def body(**extra):
    return {"collected_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), "is_up": True, **extra}


def test_good_traffic_becomes_columns():
    assert traffic_columns(GOOD) == {"requests": 120, "request_seconds": 30, "top_path": "/api/poll", "top_path_requests": 100}


def test_nothing_sent_is_no_columns():
    assert traffic_columns(None) == {}


@pytest.mark.parametrize(
    "bad",
    [
        "x", 5, [], [GOOD], {}, {"requests": 5}, {**GOOD, "requests": -1}, {**GOOD, "seconds": 0}, {**GOOD, "seconds": 3601},
        {**GOOD, "requests": MAX_REQUESTS + 1}, {**GOOD, "top_path_requests": 121}, {**GOOD, "requests": "many"},
        {**GOOD, "top_path": 5}, {**GOOD, "seconds": 1.5}, {**GOOD, "requests": None},
    ],
)
def test_a_bad_value_is_dropped_whole(bad):
    assert traffic_columns(bad) == {}


def test_the_query_string_and_secrets_are_removed_again_here():
    cols = traffic_columns({**GOOD, "top_path": "/poll?token=abcdef1234567890&u=me@x.com"})
    assert cols["top_path"] == "/poll"
    cols = traffic_columns({**GOOD, "top_path": "/r/Bearer abcdefghijklmnopqrstuvwxyz0123456789"})
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in cols["top_path"]


def test_a_long_path_is_cut_and_an_empty_one_means_no_top():
    assert len(traffic_columns({**GOOD, "top_path": "/" + "a" * 1000})["top_path"]) <= 200
    cols = traffic_columns({**GOOD, "top_path": ""})
    assert cols["top_path"] is None and cols["top_path_requests"] == 0


def test_unknown_fields_are_ignored():
    assert traffic_columns({**GOOD, "ips": ["203.0.113.1"]})["requests"] == 120


def test_ingest_stores_the_columns_on_the_metrics_row_only(client):
    api, db = client
    assert api.post("/ingest", json=body(traffic=GOOD)).status_code == 200
    row = db.rows("metrics")[0]
    assert (row["requests"], row["request_seconds"], row["top_path"], row["top_path_requests"]) == (120, 30, "/api/poll", 100)
    assert "traffic" not in row and "requests" not in db.rows("site_status")[0]


@pytest.mark.parametrize("bad", ["x", {"requests": -5}, [1], 12, {**GOOD, "top_path_requests": 999}])
def test_a_bad_traffic_value_never_costs_the_sample(client, bad):
    api, db = client
    assert api.post("/ingest", json=body(traffic=bad)).status_code == 200
    row = db.rows("metrics")[0]
    assert "requests" not in row and row["is_up"] is True


def test_a_sample_without_traffic_has_no_traffic_columns(client):
    api, db = client
    api.post("/ingest", json=body())
    assert "requests" not in db.rows("metrics")[0]


def test_the_collector_payload_goes_through(client):
    from collector.sender import build_payload  # the real shape the collector sends
    from collector.metrics import SystemMetrics
    from collector.site_check import SiteCheck

    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    payload = build_payload(now, SystemMetrics(1.0, 0.0, 0.0, 2.0, 3.0), SiteCheck(True, 200, 50), None, None, GOOD)
    api, db = client
    assert api.post("/ingest", json=payload).status_code == 200
    assert db.rows("metrics")[0]["top_path"] == "/api/poll"


def test_the_database_has_the_columns_the_api_writes():
    for column in ("requests", "request_seconds", "top_path", "top_path_requests"):
        assert f"add column {column} " in MIGRATION
