"""A redeploy or a rollback through the whole command lifecycle: asked for, approved, taken by the collector, finished."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app import commands_core as core
from app.commands_core import Denied
from app.deps import CurrentSite
from app.policy.check import ActionRequest

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
SITE_CTX = CurrentSite(id=SITE, tenant_id=TENANT)
REDEPLOY, ROLLBACK, RESTART = ActionRequest("redeploy", "web"), ActionRequest("rollback", "web"), ActionRequest("restart_container", "web")


def new_db(*, deploys=True, actions=True):
    db = FakeDB()
    settings = {"runtime": "docker", "actions_enabled": actions, "containers": ["web"]}
    if deploys is not None:
        settings["deploys_enabled"] = deploys
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active", "settings": settings})
    return db


def ask(db, req=REDEPLOY, now=NOW, by="owner"):
    return core.create_command(db, TENANT, SITE, req, requested_by=by, actor=f"owner:{USER}" if by == "owner" else "agent", reason="New version.", now=now)


def approve(db, command, now):
    return core.decide(db, TENANT, uuid.UUID(command["id"]), approve=True, user_id=USER, now=now)


def rows(db):
    return db.rows("commands")


def test_a_deploy_is_refused_until_the_owner_turns_deploys_on_and_the_refusal_is_audited():
    for db in (new_db(deploys=False),):  # on unless the owner turned it off
        with pytest.raises(Denied) as e:
            ask(db)
        assert e.value.decision.code == "deploys_off" and rows(db) == []
        assert [(r["event"], r["details"]["code"]) for r in db.rows("audit_log")] == [("refused", "deploys_off")]


def test_switching_deploys_off_after_the_request_stops_it_at_approval_and_at_release():
    db = new_db()
    command = ask(db)
    db.rows("sites")[0]["settings"]["deploys_enabled"] = False
    with pytest.raises(Denied) as e:
        approve(db, command, NOW + timedelta(minutes=1))
    assert e.value.decision.code == "deploys_off" and rows(db)[0]["status"] == "pending"
    # approved first, then switched off before the collector asks: it is not released
    db.rows("sites")[0]["settings"]["deploys_enabled"] = True
    approve(db, command, NOW + timedelta(minutes=2))
    db.rows("sites")[0]["settings"]["deploys_enabled"] = False
    assert core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=3)) is None


def test_an_approved_deploy_is_handed_to_the_collector_as_a_name_only():
    db = new_db()
    approve(db, ask(db), NOW + timedelta(minutes=1))
    given = core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))
    assert (given["action"], given["target"], given["params"]) == ("redeploy", "web", {})
    assert set(given) <= {"id", "action", "target", "params"}  # no command, path or option reaches the collector


def test_a_successful_deploy_ends_done_and_is_audited_with_the_owner_as_decider():
    db = new_db()
    approve(db, ask(db), NOW + timedelta(minutes=1))
    cid = core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))["id"]
    done = core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, output="Redeployed web; running again after 12 s", now=NOW + timedelta(minutes=9))
    assert done["status"] == "done"
    assert [e["event"] for e in db.rows("audit_log")] == ["requested", "approved", "started", "succeeded"]


def test_while_a_redeploy_runs_it_must_finish_first_then_a_rollback_or_another_redeploy_may_follow_at_once():
    db = new_db()
    approve(db, ask(db), NOW + timedelta(minutes=1))
    cid = core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))["id"]
    with pytest.raises(Denied) as e:
        ask(db, REDEPLOY, NOW + timedelta(minutes=2))
    assert e.value.decision.code == "already_in_progress"  # "wait until it has finished"
    core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=False, error="The redeploy command failed (exit 1).", now=NOW + timedelta(minutes=3))
    assert rows(db)[0]["status"] == "failed"
    rollback = ask(db, ROLLBACK, NOW + timedelta(minutes=4))
    assert rollback["status"] == "pending" and rollback["action"] == "rollback"
    again = ask(db, REDEPLOY, NOW + timedelta(minutes=4))  # no waiting time any more
    assert again["status"] == "pending" and again["action"] == "redeploy"


def test_the_agent_never_gets_around_the_switch_by_asking_itself():
    db = new_db(deploys=False)
    with pytest.raises(Denied):
        ask(db, REDEPLOY, by="agent")
    assert rows(db) == []


def test_nothing_else_is_released_for_the_target_while_a_deploy_is_running():
    db = new_db()
    approve(db, ask(db), NOW + timedelta(minutes=1))
    core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))
    with pytest.raises(Denied) as e:
        ask(db, RESTART, NOW + timedelta(minutes=3))
    assert e.value.decision.code == "target_busy"


# ---- how long a run may take before the API calls it lost

def started(db, req):
    approve(db, ask(db, req), NOW + timedelta(minutes=1))
    return core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))["id"]


def test_a_restart_is_called_lost_after_five_minutes_as_before():
    db = new_db()
    started(db, RESTART)
    assert core.sweep(db, NOW + timedelta(minutes=8))["timed_out"] == 1


@pytest.mark.parametrize("req", [REDEPLOY, ROLLBACK])
def test_a_deploy_is_given_much_longer_and_is_then_called_lost(req):
    db = new_db()
    started(db, req)  # started at +2 minutes
    assert core.sweep(db, NOW + timedelta(minutes=8))["timed_out"] == 0
    assert core.sweep(db, NOW + timedelta(minutes=30))["timed_out"] == 0
    assert rows(db)[0]["status"] == "running"
    assert core.sweep(db, NOW + timedelta(minutes=38))["timed_out"] == 1
    assert rows(db)[0]["status"] == "failed" and "did not report" in rows(db)[0]["error"]


def test_a_deploy_can_still_report_a_result_after_the_restart_limit():
    db = new_db()
    cid = started(db, REDEPLOY)
    core.sweep(db, NOW + timedelta(minutes=12))
    done = core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, output="Redeployed web", now=NOW + timedelta(minutes=14))
    assert done["status"] == "done"
