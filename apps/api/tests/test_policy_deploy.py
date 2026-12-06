"""Redeploy and rollback are held to more than a restart: their own switch, a longer wait, a smaller daily number."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app import sites as sites_module
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.policy.check import ActionRequest, Limits, PastCommand, SiteContext, check_action
from app.policy.store import check_for_site, site_context_from_row
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, OTHER_TENANT, OTHER_SITE, USER = (uuid.uuid4() for _ in range(5))


def site(**over):
    base = dict(status="active", runtime="docker", actions_enabled=True, allowed_targets=("web", "worker"), deploys_enabled=True)
    return SiteContext(**{**base, **over})


def ask(action="redeploy", target="web", past=(), ctx=None, **kwargs):
    return check_action(ActionRequest(action, target, **kwargs), ctx or site(), list(past), NOW)


def past(action="redeploy", target="web", status="done", minutes_ago=1):
    return PastCommand(action, target, status, NOW - timedelta(minutes=minutes_ago))


def test_redeploy_and_rollback_need_their_own_switch_not_just_actions_on():
    for action in ("redeploy", "rollback"):
        assert ask(action, ctx=site(deploys_enabled=False)).code == "deploys_off"
        assert ask(action).allowed
    assert ask("restart_container", ctx=site(deploys_enabled=False)).allowed  # a restart does not need it


def test_the_deploy_switch_does_not_turn_actions_on():
    assert ask(ctx=site(actions_enabled=False)).code == "actions_off"
    assert ask("restart_container", ctx=site(actions_enabled=False)).code == "actions_off"


def test_the_switch_is_on_by_default_and_only_a_real_false_turns_it_off():
    for value in (None, "true", 1, "yes", [True], {}, True):
        assert site_context_from_row({"status": "active", "settings": {"actions_enabled": True, "deploys_enabled": value}}).deploys_enabled is True
    assert site_context_from_row({"status": "active", "settings": {"deploys_enabled": False}}).deploys_enabled is False
    assert site_context_from_row({"status": "active", "settings": {"actions_enabled": True}}).deploys_enabled is True
    assert site_context_from_row({"status": "active", "settings": "garbage"}).deploys_enabled is True


def test_a_deploy_that_finished_may_be_asked_again_at_once_but_a_restart_waits_ten_minutes():
    assert ask(past=[past(minutes_ago=1)]).allowed
    assert ask(past=[past(minutes_ago=1, status="failed")]).allowed
    # A waiting time can still be set.
    assert check_action(ActionRequest("redeploy", "web"), site(), [past(minutes_ago=29)], NOW, Limits(deploy_cooldown=timedelta(minutes=30))).code == "cooldown"
    assert ask("restart_container", past=[past("restart_container", minutes_ago=11)]).allowed
    assert ask("restart_container", past=[past("restart_container", minutes_ago=9)]).code == "cooldown"


def test_a_rollback_may_follow_a_redeploy_at_once_because_that_is_the_way_back():
    assert ask("rollback", past=[past("redeploy", minutes_ago=1, status="failed")]).allowed


def test_nothing_else_touches_a_target_while_a_deploy_runs_on_it_and_the_other_way_round():
    for running in ("approved", "running"):
        assert ask("restart_container", past=[past("redeploy", status=running)]).code == "target_busy"
        assert ask("rollback", past=[past("redeploy", status=running)]).code == "target_busy"
        assert ask("redeploy", past=[past("restart_container", status=running)]).code == "target_busy"
    assert ask("redeploy", past=[past("redeploy", status="running")]).code == "already_in_progress"
    assert ask("redeploy", target="worker", past=[past("redeploy", status="running")]).allowed  # another target is free


def test_no_daily_number_of_deploys_by_default_but_one_can_be_set():
    many = [past("redeploy", target="worker", minutes_ago=30 * (i + 1)) for i in range(10)]
    assert ask("redeploy", past=many).allowed
    assert ask("rollback", past=many).allowed
    three = many[:3]
    limited = Limits(max_deploys_per_day=3)
    assert check_action(ActionRequest("redeploy", "web"), site(), three, NOW, limited).code == "daily_deploy_limit"
    assert check_action(ActionRequest("restart_container", "web"), site(), three, NOW, limited).allowed  # a restart is not a deploy
    old = [past("redeploy", target="worker", minutes_ago=60 * 25) for _ in range(3)]
    assert check_action(ActionRequest("redeploy", "web"), site(), old, NOW, limited).allowed  # older than a day


def test_a_general_daily_limit_when_set_still_applies_to_deploys():
    five = [past("restart_container", target="worker", minutes_ago=60 * (i + 1)) for i in range(5)]
    assert ask("redeploy", past=five).allowed  # no general limit by default
    assert check_action(ActionRequest("redeploy", "web"), site(), five, NOW, Limits(max_per_day=5)).code == "daily_limit"


def test_deploys_still_need_a_verified_site_a_plain_target_and_no_parameters():
    assert ask(ctx=site(status="suspended")).code == "site_not_active"
    assert ask(target="db").allowed  # no allowed list any more
    assert ask(params={"tag": "latest"}).code == "unexpected_params"
    assert ask(target="-rf").code == "bad_target"


def test_the_decision_is_made_from_the_database_rows_too():
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active", "settings": {"actions_enabled": True, "containers": ["web"], "deploys_enabled": False}})
    assert check_for_site(db, TENANT, SITE, ActionRequest("redeploy", "web"), NOW).code == "deploys_off"
    del db.rows("sites")[0]["settings"]["deploys_enabled"]  # on unless turned off
    assert check_for_site(db, TENANT, SITE, ActionRequest("redeploy", "web"), NOW).allowed


# ---- the switch itself

@pytest.fixture
def api(monkeypatch):
    db = FakeDB()
    for sid, tenant in ((SITE, TENANT), (OTHER_SITE, OTHER_TENANT)):
        db.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "name": "Acme", "status": "active", "settings": {"runtime": "docker", "containers": ["web"]}})
    monkeypatch.setattr(sites_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def settings_of(db, sid=SITE):
    return next(s for s in db.rows("sites") if s["id"] == str(sid))["settings"]


def test_the_deploy_switch_starts_on_and_is_changed_on_its_own_with_an_audit_entry(api):
    client, db = api
    assert "deploys_enabled" not in settings_of(db)
    r = client.post(f"/sites/{SITE}/settings", json={"deploys_enabled": False})
    assert r.status_code == 200 and r.json()["deploys_enabled"] is False and r.json()["actions_enabled"] is True
    assert settings_of(db)["deploys_enabled"] is False and "actions_enabled" not in settings_of(db)
    [entry] = [e for e in db.rows("audit_log") if e["event"] == "settings_changed"]
    assert entry["details"]["deploys_enabled"] is False and entry["details"]["actions_enabled"] is True
    assert client.post(f"/sites/{SITE}/settings", json={"deploys_enabled": True}).json()["deploys_enabled"] is True
    assert client.post(f"/sites/{SITE}/settings", json={"actions_enabled": False}).json()["deploys_enabled"] is True  # actions off leaves it alone


@pytest.mark.parametrize("bad", ["yes", "true", 1, 0, [], {}])
def test_only_a_real_boolean_changes_the_deploy_switch(api, bad):
    client, db = api
    assert client.post(f"/sites/{SITE}/settings", json={"deploys_enabled": bad}).status_code == 422
    assert "deploys_enabled" not in settings_of(db)


def test_another_tenants_site_cannot_be_changed(api):
    client, db = api
    assert client.post(f"/sites/{OTHER_SITE}/settings", json={"deploys_enabled": True}).status_code == 404
    assert "deploys_enabled" not in settings_of(db, OTHER_SITE)


def test_an_empty_change_is_still_refused(api):
    assert api[0].post(f"/sites/{SITE}/settings", json={}).status_code == 422
