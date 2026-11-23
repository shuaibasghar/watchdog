import uuid

import pytest
from app import commands_api
from app.config import get_settings
from app.deps import CurrentSite, CurrentUser, get_current_site, get_current_user
from app.main import app
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
SITE, OTHER_SITE = uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active",
                               "settings": {"runtime": "docker", "actions_enabled": True, "containers": ["web", "worker"]}})
    fake.rows("sites").append({"id": str(OTHER_SITE), "tenant_id": str(OTHER_TENANT), "status": "active",
                               "settings": {"runtime": "docker", "actions_enabled": True, "containers": ["web"]}})
    monkeypatch.setattr(commands_api, "get_supabase", lambda: fake)
    return fake


@pytest.fixture
def owner(db):
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def collector(db):
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    yield TestClient(app)
    app.dependency_overrides.clear()


def both():
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    return TestClient(app)


def ask(client, action="restart_container", target="web", site=SITE, **extra):
    return client.post("/commands", json={"site_id": str(site), "action": action, "target": target, **extra})


# ---- the whole way through

def test_request_approve_pick_up_and_report_back(db):
    client = both()
    try:
        created = ask(client)
        assert created.status_code == 201
        command = created.json()
        assert command["status"] == "pending" and command["requested_by"] == "owner" and command["site_id"] == str(SITE)

        approved = client.post(f"/commands/{command['id']}/approve")
        assert approved.status_code == 200 and approved.json()["status"] == "approved" and approved.json()["decided_via"] == "dashboard"

        work = client.get("/commands/next").json()["command"]
        assert work == {"id": command["id"], "action": "restart_container", "target": "web", "params": {}}
        assert client.get("/commands/next").json() == {"command": None}  # handed out once

        result = client.post(f"/commands/{command['id']}/result", json={"status": "done", "output": "web restarted"})
        assert result.status_code == 200 and result.json() == {"status": "done"}
    finally:
        app.dependency_overrides.clear()
    assert [e["event"] for e in db.rows("audit_log")] == ["requested", "approved", "started", "succeeded"]
    assert [e["actor"] for e in db.rows("audit_log")] == [f"owner:{USER}", f"owner:{USER}", "collector", "collector"]
    assert db.rows("commands")[0]["status"] == "done"


def test_a_rejected_request_is_never_handed_to_the_collector(db):
    client = both()
    try:
        command = ask(client).json()
        assert client.post(f"/commands/{command['id']}/reject").json()["status"] == "rejected"
        assert client.get("/commands/next").json() == {"command": None}
    finally:
        app.dependency_overrides.clear()


# ---- what the dashboard may do

def test_the_dashboard_gets_a_safe_view_without_internal_fields(owner):
    command = ask(owner).json()
    assert set(command) == {"id", "site_id", "action", "target", "status", "reason", "requested_by", "requested_at", "expires_at", "decided_at", "decided_via"}


@pytest.mark.parametrize(
    "setup, kwargs, status",
    [
        ("off", {}, 403),
        ("none", {"action": "delete_server"}, 403),
        ("none", {"target": "db"}, 403),
        ("none", {"target": "-rf"}, 403),
        ("none", {"site": OTHER_SITE}, 404),
        ("none", {"site": uuid.uuid4()}, 404),
    ],
)
def test_requests_the_policy_refuses_get_the_right_status(db, owner, setup, kwargs, status):
    if setup == "off":
        db.rows("sites")[0]["settings"]["actions_enabled"] = False
    response = ask(owner, **kwargs)
    assert response.status_code == status and response.json()["detail"]
    assert db.rows("commands") == []


def test_the_same_request_twice_is_a_conflict(owner):
    assert ask(owner).status_code == 201
    assert ask(owner).status_code == 409


@pytest.mark.parametrize(
    "body",
    [{}, {"site_id": "nope", "action": "restart_container", "target": "web"}, {"action": "restart_container", "target": "web"},
     {"site_id": str(SITE), "action": "restart_container", "target": "web", "params": {"force": True}},
     {"site_id": str(SITE), "action": "x" * 41, "target": "web"}, {"site_id": str(SITE), "action": "restart_container", "target": "y" * 101}],
)
def test_a_malformed_request_is_refused_before_anything_happens(db, owner, body):
    assert owner.post("/commands", json=body).status_code == 422
    assert db.rows("commands") == [] and db.rows("audit_log") == []


def test_approving_twice_or_after_rejecting_is_a_conflict(owner):
    command = ask(owner).json()
    assert owner.post(f"/commands/{command['id']}/approve").status_code == 200
    assert owner.post(f"/commands/{command['id']}/approve").status_code == 409
    assert owner.post(f"/commands/{command['id']}/reject").status_code == 409


def test_another_accounts_commands_look_like_they_do_not_exist(db, owner):
    db.rows("commands").append({"id": str(uuid.uuid4()), "tenant_id": str(OTHER_TENANT), "site_id": str(OTHER_SITE), "action": "restart_container",
                                "target": "web", "status": "pending", "expires_at": "2999-01-01T00:00:00+00:00", "requested_at": "2026-01-01T00:00:00+00:00"})
    foreign = db.rows("commands")[0]["id"]
    for path in ("approve", "reject"):
        assert owner.post(f"/commands/{foreign}/{path}").status_code == 404
    assert owner.post(f"/commands/{uuid.uuid4()}/approve").status_code == 404
    assert owner.post("/commands/not-a-uuid/approve").status_code == 422
    assert db.rows("commands")[0]["status"] == "pending"


def test_an_approval_after_the_site_was_switched_off_is_refused(db, owner):
    command = ask(owner).json()
    db.rows("sites")[0]["settings"]["actions_enabled"] = False
    response = owner.post(f"/commands/{command['id']}/approve")
    assert response.status_code == 403 and "switched off" in response.json()["detail"]
    assert db.rows("commands")[0]["status"] == "pending"


def test_the_dashboard_endpoints_need_a_login(db):
    client = TestClient(app)
    assert client.post("/commands", json={"site_id": str(SITE), "action": "restart_container", "target": "web"}).status_code == 401
    assert client.post(f"/commands/{uuid.uuid4()}/approve").status_code == 401
    assert client.post(f"/commands/{uuid.uuid4()}/reject").status_code == 401


def test_the_browser_may_call_the_approval_endpoints_from_the_dashboard_origin(owner):
    origin = get_settings().web_origin
    response = owner.options(
        f"/commands/{uuid.uuid4()}/approve",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization"},
    )
    assert response.status_code == 200 and response.headers["access-control-allow-origin"] == origin


# ---- what the collector may do

def test_the_collector_endpoints_need_the_site_token(db, monkeypatch):
    # The token lookup must not reach a real database in a test.
    monkeypatch.setattr("app.deps.get_supabase", lambda: db)
    client = TestClient(app)
    assert client.get("/commands/next").status_code == 401
    assert client.post(f"/commands/{uuid.uuid4()}/result", json={"status": "done"}).status_code == 401
    assert client.get("/commands/next", headers={"Authorization": "Bearer wd_wrong"}).status_code == 401


def test_a_collector_with_nothing_to_do_gets_an_empty_answer(collector):
    assert collector.get("/commands/next").json() == {"command": None}


@pytest.mark.parametrize(
    "body",
    [{}, {"status": "success"}, {"status": "done", "extra": 1}, {"status": "done", "output": "x" * 10_001}, {"status": "failed", "error": "y" * 10_001}, {"output": "x"}],
)
def test_a_malformed_result_is_refused(db, collector, body):
    assert collector.post(f"/commands/{uuid.uuid4()}/result", json=body).status_code == 422


def test_a_result_for_a_command_that_is_not_there_or_not_running(db, collector):
    assert collector.post(f"/commands/{uuid.uuid4()}/result", json={"status": "done"}).status_code == 404
    db.rows("commands").append({"id": str(uuid.uuid4()), "tenant_id": str(TENANT), "site_id": str(SITE), "action": "restart_container", "target": "web",
                                "status": "approved", "expires_at": "2999-01-01T00:00:00+00:00", "requested_at": "2026-01-01T00:00:00+00:00"})
    assert collector.post(f"/commands/{db.rows('commands')[0]['id']}/result", json={"status": "done"}).status_code == 409


def test_a_collector_cannot_report_on_another_sites_command(db, collector):
    db.rows("commands").append({"id": str(uuid.uuid4()), "tenant_id": str(OTHER_TENANT), "site_id": str(OTHER_SITE), "action": "restart_container", "target": "web",
                                "status": "running", "expires_at": "2999-01-01T00:00:00+00:00", "requested_at": "2026-01-01T00:00:00+00:00"})
    response = collector.post(f"/commands/{db.rows('commands')[0]['id']}/result", json={"status": "done"})
    assert response.status_code == 404 and db.rows("commands")[0]["status"] == "running"


def test_a_failure_report_is_stored_as_failed(db):
    client = both()
    try:
        command = ask(client).json()
        client.post(f"/commands/{command['id']}/approve")
        client.get("/commands/next")
        assert client.post(f"/commands/{command['id']}/result", json={"status": "failed", "error": "docker: no such container"}).json() == {"status": "failed"}
    finally:
        app.dependency_overrides.clear()
    assert db.rows("commands")[0]["error"] == "docker: no such container"
