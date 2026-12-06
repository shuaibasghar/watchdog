"""POST /ingest as the collector meets it: who may send, what is accepted, and what a resent or late sample does."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app import deps as deps_module
from app import ingest as ingest_module
from app.main import app
from app.security import hash_token
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, SITE, OTHER_TENANT, OTHER_SITE, PENDING, SUSPENDED = (uuid.uuid4() for _ in range(6))
TOKENS = {SITE: "wd_token-of-the-first-site", OTHER_SITE: "wd_token-of-the-other-site", PENDING: "wd_token-of-pending", SUSPENDED: "wd_token-of-suspended"}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    for sid, tenant, status in ((SITE, TENANT, "active"), (OTHER_SITE, OTHER_TENANT, "active"), (PENDING, TENANT, "pending_verification"), (SUSPENDED, TENANT, "suspended")):
        fake.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "status": status, "collector_token_hash": hash_token(TOKENS[sid]), "settings": {}})
    monkeypatch.setattr(deps_module, "get_supabase", lambda: fake)
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: fake)
    return fake


@pytest.fixture
def api(db):
    return TestClient(app)


def when(minutes_ago=1):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def send(api, token=TOKENS[SITE], **fields):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return api.post("/ingest", json={"collected_at": when(), "is_up": True, **fields}, headers=headers)


# ---- who may send

@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Basic abc", "wd_token-of-the-first-site", "Bearer wrong", "Bearer wd_token-of-the-first-sit", "Bearer WD_TOKEN-OF-THE-FIRST-SITE"])
def test_a_missing_or_wrong_token_is_refused_the_same_way_every_time(api, header):
    r = api.post("/ingest", json={"collected_at": when()}, headers={"Authorization": header} if header is not None else {})
    assert r.status_code == 401 and r.json()["detail"] == "invalid or missing collector token" and r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("site", [PENDING, SUSPENDED])
def test_a_site_whose_domain_is_not_proven_is_not_accepted_even_with_its_real_token(api, db, site):
    assert send(api, TOKENS[site]).status_code == 401
    assert db.rows("metrics") == []


def test_the_site_and_the_tenant_come_from_the_token_never_from_the_body(api, db):
    r = send(api, site_id=str(OTHER_SITE), tenant_id=str(OTHER_TENANT))
    assert r.status_code == 200
    row = db.rows("metrics")[0]
    assert (row["site_id"], row["tenant_id"]) == (str(SITE), str(TENANT))
    assert [s["site_id"] for s in db.rows("site_status")] == [str(SITE)]


def test_two_collectors_write_to_their_own_sites_only(api, db):
    send(api, TOKENS[SITE], cpu_percent=10)
    send(api, TOKENS[OTHER_SITE], cpu_percent=90)
    by_site = {r["site_id"]: r["cpu_percent"] for r in db.rows("metrics")}
    assert by_site == {str(SITE): 10, str(OTHER_SITE): 90}


def test_the_token_is_not_written_anywhere(api, db):
    send(api)
    assert TOKENS[SITE] not in str({t: rows for t, rows in db.tables.items() if t != "sites"})


# ---- what is accepted

def test_a_sample_with_only_the_time_is_accepted_because_every_measurement_is_optional(api, db):
    assert api.post("/ingest", json={"collected_at": when()}, headers={"Authorization": f"Bearer {TOKENS[SITE]}"}).status_code == 200
    assert len(db.rows("metrics")) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"cpu_percent": 100.1}, {"cpu_percent": -0.1}, {"ram_percent": 101}, {"disk_percent": -5}, {"cpu_steal_percent": 120}, {"cpu_iowait_percent": -1},
        {"response_time_ms": -1}, {"http_status": 99}, {"http_status": 600}, {"cpu_percent": "high"}, {"response_time_ms": "slow"}, {"response_time_ms": 12.5},
        {"collected_at": "yesterday"}, {"collected_at": None}, {"collected_at": 12345}, {"collected_at": "2026-11-05T12:00:00"},
        {"collected_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()},
    ],
)
def test_a_value_outside_what_a_server_can_report_is_refused_with_422_and_nothing_is_stored(api, db, bad):
    r = api.post("/ingest", json={"is_up": True, **{"collected_at": when(), **bad}}, headers={"Authorization": f"Bearer {TOKENS[SITE]}"})
    assert r.status_code == 422 and db.rows("metrics") == [] and db.rows("site_status") == []


def test_a_time_without_a_zone_is_never_guessed(api):
    r = api.post("/ingest", json={"collected_at": "2026-11-05T12:00:00"}, headers={"Authorization": f"Bearer {TOKENS[SITE]}"})
    assert r.status_code == 422 and "timezone" in r.text.lower() or r.status_code == 422


@pytest.mark.parametrize("edge", [{"cpu_percent": 0}, {"cpu_percent": 100}, {"ram_percent": 100.0}, {"http_status": 100}, {"http_status": 599}, {"response_time_ms": 0}])
def test_the_edges_of_the_ranges_are_accepted(api, edge):
    assert send(api, **edge).status_code == 200


def test_the_clock_of_a_collector_may_run_a_little_ahead_but_not_far(api):
    assert send(api, collected_at=(datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()).status_code == 200
    assert send(api, collected_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()).status_code == 422


def test_unknown_fields_from_a_newer_collector_are_ignored_not_refused(api, db):
    assert send(api, brand_new_measurement=5, nested={"a": [1, 2]}).status_code == 200
    assert "brand_new_measurement" not in db.rows("metrics")[0]


def test_a_body_that_is_not_json_or_not_an_object_is_refused(api):
    h = {"Authorization": f"Bearer {TOKENS[SITE]}", "Content-Type": "application/json"}
    for body in ("not json", "[]", "null", '"x"', ""):
        assert api.post("/ingest", content=body, headers=h).status_code == 422


# ---- what is stored

def test_the_live_status_is_the_newest_sample_with_the_measurements_of_that_sample(api, db):
    send(api, cpu_percent=33.3, ram_percent=44.4, disk_percent=55.5, response_time_ms=120, http_status=200, is_up=True)
    status = db.rows("site_status")[0]
    assert (status["cpu_percent"], status["ram_percent"], status["disk_percent"], status["response_time_ms"], status["http_status"], status["is_up"]) == (33.3, 44.4, 55.5, 120, 200, True)


# ---- a resent sample and a late one

def test_a_resent_sample_is_stored_once_and_the_answer_is_still_ok(api, db):
    payload = {"collected_at": when(), "cpu_percent": 10.0, "is_up": True}
    headers = {"Authorization": f"Bearer {TOKENS[SITE]}"}
    assert [api.post("/ingest", json=payload, headers=headers).status_code for _ in range(3)] == [200, 200, 200]
    assert len(db.rows("metrics")) == 1


def test_a_resent_sample_does_not_overwrite_a_newer_live_status(api, db):
    old = when(5)
    send(api, collected_at=old, cpu_percent=10.0)
    send(api, collected_at=when(1), cpu_percent=70.0)
    send(api, collected_at=old, cpu_percent=10.0)  # the same old sample again
    assert db.rows("site_status")[0]["cpu_percent"] == 70.0


def test_a_late_older_sample_is_kept_in_the_history_but_does_not_make_the_site_look_older(api, db):
    send(api, collected_at=when(1), cpu_percent=70.0, is_up=True)
    send(api, collected_at=when(5), cpu_percent=10.0, is_up=False)  # it was held back and arrives late
    assert len(db.rows("metrics")) == 2
    status = db.rows("site_status")[0]
    assert status["cpu_percent"] == 70.0 and status["is_up"] is True


def test_a_newer_sample_replaces_the_status(api, db):
    send(api, collected_at=when(5), cpu_percent=10.0)
    send(api, collected_at=when(1), cpu_percent=70.0)
    assert db.rows("site_status")[0]["cpu_percent"] == 70.0 and len(db.rows("site_status")) == 1


def test_a_sample_more_than_a_day_old_is_refused_as_a_broken_clock_or_a_replay_and_one_just_inside_is_not(api, db):
    assert send(api, collected_at=when(60 * 24 + 5)).status_code == 422
    assert send(api, collected_at="2020-01-01T00:00:00+00:00").status_code == 422
    assert send(api, collected_at=when(60 * 23)).status_code == 200
    assert len(db.rows("metrics")) == 1


@pytest.mark.parametrize("number", [1_700_000_000, 1_700_000_000.5, 0, True])
def test_a_time_given_as_a_number_is_refused_even_if_it_would_be_a_good_time(api, number):
    assert send(api, collected_at=int(datetime.now(timezone.utc).timestamp()) if number is True else number).status_code == 422


def test_a_late_sample_does_not_change_the_containers_or_the_environment_either(api, db):
    up = [{"name": "web", "kind": "container", "state": "running"}]
    down = [{"name": "web", "kind": "container", "state": "stopped"}]
    good = {"docker": True, "pm2": False, "monitored_containers": 1, "pm2_processes": 0, "proxy": "caddy", "hints": []}
    send(api, collected_at=when(1), services=up, environment=good)
    send(api, collected_at=when(5), services=down, environment={**good, "proxy": "nginx"})
    assert [s["state"] for s in db.rows("site_services")] == ["running"]
    assert next(s for s in db.rows("sites") if s["id"] == str(SITE))["environment"]["proxy"] == "caddy"


def test_a_late_sample_still_stores_its_error_lines_because_they_carry_their_own_times(api, db):
    line = {"occurred_at": when(6), "source": "caddy", "message": "GET /x returned 502", "http_status": 502}
    send(api, collected_at=when(1))
    send(api, collected_at=when(5), logs=[line])
    assert [r["message"] for r in db.rows("error_logs")] == ["GET /x returned 502"]


# ---- paused by the owner

def test_a_paused_site_is_answered_but_nothing_is_stored(api, db):
    db.rows("sites")[0]["settings"] = {"collector_paused": True}
    r = send(api)
    assert r.status_code == 200 and r.json() == {"status": "paused"}
    assert db.rows("metrics") == [] and db.rows("site_status") == []
    db.rows("sites")[0]["settings"] = {"collector_paused": False}
    assert send(api).json() == {"status": "ok"} and len(db.rows("metrics")) == 1
