import uuid

import pytest
from app import sites as sites_module
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.policy.check import ActionRequest, check_action
from app.policy.store import load_site_context
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
SITE, OTHER_SITE = uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active",
                               "settings": {"runtime": "docker", "proxy": "caddy", "containers": ["web"]}})
    fake.rows("sites").append({"id": str(OTHER_SITE), "tenant_id": str(OTHER_TENANT), "name": "Theirs", "status": "active", "settings": {"runtime": "docker"}})
    monkeypatch.setattr(sites_module, "get_supabase", lambda: fake)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(db):
    return TestClient(app)


def change(client, site=SITE, **body):
    return client.post(f"/sites/{site}/settings", json=body)


def stored(db, site=SITE):
    return next(s for s in db.rows("sites") if s["id"] == str(site))["settings"]


def test_actions_start_off_and_the_owner_can_turn_them_on_and_off(client, db):
    assert "actions_enabled" not in stored(db)
    assert change(client, actions_enabled=True).json() == {"actions_enabled": True, "deploys_enabled": False, "code_access": False, "allowed_targets": ["web"]}
    assert stored(db)["actions_enabled"] is True
    assert change(client, actions_enabled=False).json()["actions_enabled"] is False
    assert stored(db)["actions_enabled"] is False


def test_the_allowed_list_is_replaced_and_duplicates_are_dropped(client, db):
    response = change(client, allowed_targets=["web", "worker", "web"])
    assert response.json() == {"actions_enabled": False, "deploys_enabled": False, "code_access": False, "allowed_targets": ["web", "worker"]}
    assert stored(db)["containers"] == ["web", "worker"]
    assert change(client, allowed_targets=[]).json()["allowed_targets"] == []


def test_other_settings_are_kept_and_a_pm2_site_uses_processes(client, db):
    change(client, actions_enabled=True, allowed_targets=["a"])
    assert stored(db)["runtime"] == "docker" and stored(db)["proxy"] == "caddy"
    db.rows("sites")[0]["settings"] = {"runtime": "pm2", "proxy": "nginx"}
    change(client, allowed_targets=["acme-api"])
    assert stored(db) == {"runtime": "pm2", "proxy": "nginx", "processes": ["acme-api"]}


def test_changing_one_thing_leaves_the_other_alone(client, db):
    change(client, actions_enabled=True)
    change(client, allowed_targets=["x"])
    assert stored(db)["actions_enabled"] is True and stored(db)["containers"] == ["x"]


@pytest.mark.parametrize(
    "body",
    [{}, {"actions_enabled": None}, {"allowed_targets": ["-rf"]}, {"allowed_targets": ["a b"]}, {"allowed_targets": ["../etc"]}, {"allowed_targets": ["web;reboot"]},
     {"allowed_targets": [""]}, {"allowed_targets": ["x" * 64]}, {"allowed_targets": [str(i) for i in range(21)]}, {"allowed_targets": "web"},
     {"actions_enabled": "yes"}, {"actions_enabled": 1}, {"actions_enabled": "true"}, {"runtime": "pm2"}, {"actions_enabled": True, "settings": {"x": 1}}],
)
def test_anything_but_the_two_settings_in_a_valid_form_is_refused(client, db, body):
    before = dict(stored(db))
    assert change(client, **body).status_code == 422
    assert stored(db) == before and db.rows("audit_log") == []


def test_another_accounts_site_is_not_found_and_not_changed(client, db):
    assert change(client, site=OTHER_SITE, actions_enabled=True).status_code == 404
    assert change(client, site=uuid.uuid4(), actions_enabled=True).status_code == 404
    assert "actions_enabled" not in stored(db, OTHER_SITE)


def test_a_site_that_is_not_verified_cannot_have_actions_turned_on(client, db):
    for status in ("pending_verification", "suspended"):
        db.rows("sites")[0]["status"] = status
        assert change(client, actions_enabled=True).status_code == 409
    assert "actions_enabled" not in stored(db)


def test_every_change_is_in_the_audit_log_with_who_did_it(client, db):
    change(client, actions_enabled=True, allowed_targets=["web", "worker"])
    [entry] = db.rows("audit_log")
    assert entry["event"] == "settings_changed" and entry["actor"] == f"owner:{USER}" and entry["site_id"] == str(SITE)
    assert entry["details"]["actions_enabled"] is True and entry["details"]["allowed_targets"] == ["web", "worker"]


def test_a_login_is_required(db):
    app.dependency_overrides.clear()
    assert TestClient(app).post(f"/sites/{SITE}/settings", json={"actions_enabled": True}).status_code == 401


def test_what_is_saved_here_is_exactly_what_the_policy_check_reads(client, db):
    request = ActionRequest("restart_container", "web")
    from datetime import datetime, timezone

    now = datetime(2026, 11, 5, tzinfo=timezone.utc)
    assert not check_action(request, load_site_context(db, TENANT, SITE), [], now).allowed  # off by default

    change(client, actions_enabled=True)
    assert check_action(request, load_site_context(db, TENANT, SITE), [], now).allowed

    change(client, allowed_targets=["worker"])
    assert check_action(request, load_site_context(db, TENANT, SITE), [], now).code == "target_not_allowed"
    change(client, actions_enabled=False)
    assert check_action(ActionRequest("restart_container", "worker"), load_site_context(db, TENANT, SITE), [], now).code == "actions_off"
