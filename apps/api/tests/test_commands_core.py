import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app import commands_core as core
from app.deps import CurrentSite
from app.policy.check import ActionRequest
from postgrest.exceptions import APIError

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, OTHER_TENANT = uuid.uuid4(), uuid.uuid4()
SITE, OTHER_SITE = uuid.uuid4(), uuid.uuid4()
USER = uuid.uuid4()
SITE_CTX = CurrentSite(id=SITE, tenant_id=TENANT)
RESTART = ActionRequest("restart_container", "web")


def at(**kw):
    return (NOW + timedelta(**kw)).isoformat()


def new_db(*, actions=True, targets=("web", "worker")):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active",
                             "settings": {"runtime": "docker", "actions_enabled": actions, "containers": list(targets)}})
    db.rows("sites").append({"id": str(OTHER_SITE), "tenant_id": str(OTHER_TENANT), "status": "active",
                             "settings": {"runtime": "docker", "actions_enabled": True, "containers": ["web"]}})
    return db


def request(db, req=RESTART, **kw):
    args = dict(requested_by="agent", actor="agent", reason="The container crashed.", now=NOW)
    return core.create_command(db, TENANT, kw.pop("site_id", SITE), req, **{**args, **kw})


def approved(db, req=RESTART, minutes=1):
    command = request(db, req)
    return core.decide(db, TENANT, uuid.UUID(command["id"]), approve=True, user_id=USER, now=NOW + timedelta(minutes=minutes))


def events(db):
    return [(e["event"], e["actor"]) for e in db.rows("audit_log")]


def command(db):
    return db.rows("commands")[0]


# ---- asking

def test_a_request_is_pending_and_nothing_else(db=None):
    db = new_db()
    row = request(db)
    assert row["status"] == "pending" and row["params"] == {} and row["requested_by"] == "agent"
    assert row["expires_at"] == at(minutes=15) and row["site_id"] == str(SITE) and row["tenant_id"] == str(TENANT)
    assert events(db) == [("proposed", "agent")]
    assert db.rows("audit_log")[0]["details"]["action"] == "restart_container"


def test_an_owner_request_is_recorded_as_requested_by_that_owner():
    db = new_db()
    core.create_command(db, TENANT, SITE, RESTART, requested_by="owner", actor=f"owner:{USER}", reason="Button.", now=NOW)
    assert events(db) == [("requested", f"owner:{USER}")]


def test_the_reason_is_redacted_and_cut():
    db = new_db()
    row = request(db, reason="Crash for ali@example.com token=abc123456789 " + "x" * 1000)
    assert "ali@example.com" not in row["reason"] and "abc123456789" not in row["reason"] and len(row["reason"]) <= 500
    assert "abc123456789" not in str(db.rows("audit_log"))


@pytest.mark.parametrize(
    "setup, req, status, code",
    [
        (dict(actions=False), RESTART, 403, "actions_off"),
        (dict(), ActionRequest("run_command", "cmd-1", {"command": ""}), 403, "bad_params"),
        (dict(), ActionRequest("delete_server", "web"), 403, "action_not_allowed"),
        (dict(), ActionRequest("restart_container", "-rf"), 403, "bad_target"),
        (dict(), ActionRequest("restart_pm2_process", "web"), 403, "wrong_runtime"),
    ],
)
def test_a_request_the_policy_refuses_is_not_stored_but_is_audited(setup, req, status, code):
    db = new_db(**setup)
    with pytest.raises(core.Denied) as info:
        request(db, req)
    assert info.value.status == status and info.value.decision.code == code
    assert db.rows("commands") == []
    assert events(db) == [("refused", "agent")] and db.rows("audit_log")[0]["details"]["code"] == code


def test_a_repeat_request_is_a_conflict_and_a_recent_run_is_a_cooldown():
    db = new_db()
    request(db)
    with pytest.raises(core.Denied) as info:
        request(db)
    assert info.value.status == 409 and info.value.decision.code == "duplicate_pending"

    db2 = new_db()
    db2.rows("commands").append({"id": str(uuid.uuid4()), "tenant_id": str(TENANT), "site_id": str(SITE), "action": "restart_container", "target": "web",
                                 "status": "done", "requested_at": at(minutes=-5), "approved_at": at(minutes=-4), "finished_at": at(minutes=-3)})
    with pytest.raises(core.Denied) as info:
        request(db2)
    assert info.value.status == 429 and info.value.decision.code == "cooldown"


def test_another_accounts_site_is_not_found_and_not_audited():
    db = new_db()
    with pytest.raises(core.Denied) as info:
        request(db, site_id=OTHER_SITE)
    assert info.value.status == 404 and db.rows("audit_log") == [] and db.rows("commands") == []


def test_two_requests_that_race_are_stopped_by_the_database_not_just_by_the_check():
    db = new_db()
    db.fail_inserts["commands"] = APIError({"code": "23505", "message": "commands_one_active_per_target_key"})
    with pytest.raises(core.Denied) as info:
        request(db)
    assert info.value.decision.code == "duplicate_pending" and info.value.status == 409


def test_other_database_errors_are_not_hidden():
    db = new_db()
    db.fail_inserts["commands"] = APIError({"code": "42501", "message": "permission denied"})
    with pytest.raises(APIError):
        request(db)


# ---- deciding

def test_approving_marks_it_approved_and_gives_the_collector_ten_minutes():
    db = new_db()
    row = request(db)
    done = core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, via="whatsapp", now=NOW + timedelta(minutes=2))
    assert done["status"] == "approved" and done["decided_via"] == "whatsapp" and done["approved_by"] == str(USER)
    assert done["expires_at"] == at(minutes=12) and done["approved_at"] == at(minutes=2)
    assert events(db)[-1] == ("approved", f"owner:{USER}")


def test_rejecting_means_nothing_runs_and_it_is_recorded():
    db = new_db()
    row = request(db)
    done = core.decide(db, TENANT, uuid.UUID(row["id"]), approve=False, user_id=USER, now=NOW)
    assert done["status"] == "rejected" and events(db)[-1] == ("rejected", f"owner:{USER}")
    assert core.claim_next(db, SITE_CTX, NOW) is None


def test_a_request_can_only_be_decided_once():
    db = new_db()
    row = request(db)
    core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    for approve in (True, False):
        with pytest.raises(core.Conflict, match="already approved"):
            core.decide(db, TENANT, uuid.UUID(row["id"]), approve=approve, user_id=USER, now=NOW)
    assert command(db)["status"] == "approved"


def test_an_answer_that_comes_too_late_expires_the_request_instead():
    db = new_db()
    row = request(db)
    with pytest.raises(core.Conflict, match="expired"):
        core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW + timedelta(minutes=15))
    assert command(db)["status"] == "expired" and ("expired", "system") in events(db)


def test_a_command_of_another_account_cannot_be_decided():
    db = new_db()
    row = request(db)
    with pytest.raises(core.NotFound):
        core.decide(db, OTHER_TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    with pytest.raises(core.NotFound):
        core.decide(db, TENANT, uuid.uuid4(), approve=True, user_id=USER, now=NOW)
    assert command(db)["status"] == "pending"


def test_approval_checks_the_rules_again_so_a_switched_off_site_cannot_be_approved():
    db = new_db()
    row = request(db)
    db.rows("sites")[0]["settings"]["actions_enabled"] = False  # the owner turned actions off after the request
    with pytest.raises(core.Denied) as info:
        core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    assert info.value.decision.code == "actions_off" and command(db)["status"] == "pending"
    assert db.rows("audit_log")[-1]["event"] == "refused" and db.rows("audit_log")[-1]["details"]["stage"] == "approval"


def test_actions_switched_off_meanwhile_cannot_be_approved():
    db = new_db()
    row = request(db)
    db.rows("sites")[0]["settings"]["actions_enabled"] = False
    with pytest.raises(core.Denied) as info:
        core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    assert info.value.decision.code == "actions_off"


def test_a_command_is_stored_with_its_params_and_handed_to_the_collector_word_for_word():
    db = new_db()
    params = {"command": "df -h"}
    row = request(db, ActionRequest("run_command", "cmd-1a2b3c4d5e", params))
    assert row["params"] == params
    core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    work = core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=1))
    assert work == {"id": row["id"], "action": "run_command", "target": "cmd-1a2b3c4d5e", "params": params}


def test_the_same_action_finishing_meanwhile_triggers_the_cooldown_at_approval():
    db = new_db()
    row = request(db)
    db.rows("commands").append({"id": str(uuid.uuid4()), "tenant_id": str(TENANT), "site_id": str(SITE), "action": "restart_container", "target": "web",
                                "status": "done", "requested_at": at(minutes=-1), "approved_at": at(minutes=-1), "finished_at": at(seconds=-30)})
    with pytest.raises(core.Denied) as info:
        core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    assert info.value.status == 429


def test_only_one_action_at_a_time_per_site():
    db = new_db()
    first = request(db)
    second = request(db, ActionRequest("restart_container", "worker"))
    core.decide(db, TENANT, uuid.UUID(first["id"]), approve=True, user_id=USER, now=NOW)
    with pytest.raises(core.Conflict, match="still running"):
        core.decide(db, TENANT, uuid.UUID(second["id"]), approve=True, user_id=USER, now=NOW)
    assert [c["status"] for c in db.rows("commands")] == ["approved", "pending"]


def test_losing_a_race_to_another_decision_is_a_conflict_not_a_second_approval(monkeypatch):
    db = new_db()
    row = request(db)
    real = core.check_for_site

    def rejected_meanwhile(*args, **kwargs):
        command(db)["status"] = "rejected"  # someone else rejected it between the read and the update
        return real(*args, **kwargs)

    monkeypatch.setattr(core, "check_for_site", rejected_meanwhile)
    with pytest.raises(core.Conflict, match="already decided"):
        core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    assert command(db)["status"] == "rejected" and "approved" not in [e for e, _ in events(db)]


# ---- the collector asks for work

def test_the_collector_gets_exactly_what_it_needs_and_the_command_becomes_running():
    db = new_db()
    approved(db)
    work = core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))
    assert work == {"id": command(db)["id"], "action": "restart_container", "target": "web", "params": {}}
    assert command(db)["status"] == "running" and command(db)["started_at"] == at(minutes=2)
    assert events(db)[-1] == ("started", "collector")


def test_a_command_is_handed_out_once():
    db = new_db()
    approved(db)
    assert core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))
    assert core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2)) is None


def test_nothing_waiting_gives_nothing_and_pending_is_never_handed_out():
    db = new_db()
    assert core.claim_next(db, SITE_CTX, NOW) is None
    request(db)
    assert core.claim_next(db, SITE_CTX, NOW) is None


def test_a_collector_only_gets_work_for_its_own_site():
    db = new_db()
    approved(db)
    assert core.claim_next(db, CurrentSite(id=OTHER_SITE, tenant_id=OTHER_TENANT), NOW) is None
    assert core.claim_next(db, CurrentSite(id=SITE, tenant_id=OTHER_TENANT), NOW) is None
    assert command(db)["status"] == "approved"


def test_an_approved_command_nobody_picks_up_in_time_expires():
    db = new_db()
    approved(db)
    assert core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=12)) is None
    assert command(db)["status"] == "expired" and ("expired", "system") in events(db)


def test_the_rules_are_checked_a_third_time_when_the_collector_asks():
    db = new_db()
    approved(db)
    db.rows("sites")[0]["settings"]["actions_enabled"] = False
    assert core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2)) is None
    row = command(db)
    assert row["status"] == "failed" and "actions_off" in row["error"]
    assert db.rows("audit_log")[-1]["event"] == "refused" and db.rows("audit_log")[-1]["details"]["stage"] == "release"


# ---- the result

def run_to_running(db):
    approved(db)
    return core.claim_next(db, SITE_CTX, NOW + timedelta(minutes=2))["id"]


def test_a_successful_result_is_stored_redacted_and_audited():
    db = new_db()
    cid = run_to_running(db)
    row = core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, output="restarted web at 10.0.0.1 token=abc123456789 " + "y" * 5000, now=NOW + timedelta(minutes=3))
    assert row["status"] == "done" and row["finished_at"] == at(minutes=3)
    out = row["result"]["output"]
    assert "10.0.0.1" not in out and "abc123456789" not in out and len(out) <= 6000
    assert events(db)[-1] == ("succeeded", "collector")


def test_a_failure_is_stored_as_failed_with_its_error():
    db = new_db()
    cid = run_to_running(db)
    row = core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=False, error="no such container", now=NOW + timedelta(minutes=3))
    assert row["status"] == "failed" and row["error"] == "no such container" and events(db)[-1] == ("failed", "collector")


def test_reporting_the_same_result_twice_is_fine_and_a_different_one_is_refused():
    db = new_db()
    cid = run_to_running(db)
    core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, now=NOW)
    again = core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, now=NOW)
    assert again["status"] == "done" and sum(1 for e, _ in events(db) if e == "succeeded") == 1
    with pytest.raises(core.Conflict):
        core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=False, now=NOW)
    assert command(db)["status"] == "done"


def test_a_result_for_a_command_that_never_ran_is_refused():
    db = new_db()
    row = approved(db)
    with pytest.raises(core.Conflict, match="not running"):
        core.record_result(db, SITE_CTX, uuid.UUID(row["id"]), ok=True, now=NOW)
    assert command(db)["status"] == "approved"


def test_a_collector_cannot_report_on_another_sites_command():
    db = new_db()
    cid = run_to_running(db)
    for other in (CurrentSite(id=OTHER_SITE, tenant_id=OTHER_TENANT), CurrentSite(id=OTHER_SITE, tenant_id=TENANT), CurrentSite(id=SITE, tenant_id=OTHER_TENANT)):
        with pytest.raises(core.NotFound):
            core.record_result(db, other, uuid.UUID(cid), ok=True, now=NOW)
    with pytest.raises(core.NotFound):
        core.record_result(db, SITE_CTX, uuid.uuid4(), ok=True, now=NOW)
    assert command(db)["status"] == "running"


# ---- closing what is stuck

def test_the_sweep_expires_unanswered_requests_and_leaves_fresh_ones():
    db = new_db()
    request(db)
    request(db, ActionRequest("restart_container", "worker"), now=NOW + timedelta(minutes=10))
    counts = core.sweep(db, NOW + timedelta(minutes=16))
    assert counts == {"expired_unanswered": 1, "expired_unclaimed": 0, "timed_out": 0}
    assert [c["status"] for c in db.rows("commands")] == ["expired", "pending"]
    assert ("expired", "system") in events(db)


def test_the_sweep_expires_an_approved_command_the_collector_never_took():
    db = new_db()
    approved(db)
    assert core.sweep(db, NOW + timedelta(minutes=12))["expired_unclaimed"] == 1
    assert command(db)["status"] == "expired"


def test_the_sweep_fails_a_run_that_never_reported_and_leaves_a_recent_one():
    db = new_db()
    cid = run_to_running(db)  # started at +2 minutes
    assert core.sweep(db, NOW + timedelta(minutes=6))["timed_out"] == 0
    assert command(db)["status"] == "running"
    assert core.sweep(db, NOW + timedelta(minutes=8))["timed_out"] == 1
    row = command(db)
    assert row["id"] == cid and row["status"] == "failed" and "did not report" in row["error"]
    assert events(db)[-1] == ("failed", "system")


def test_the_sweep_does_nothing_twice_and_ignores_finished_commands():
    db = new_db()
    cid = run_to_running(db)
    core.record_result(db, SITE_CTX, uuid.UUID(cid), ok=True, now=NOW + timedelta(minutes=3))
    request(db, ActionRequest("restart_container", "worker"))
    first = core.sweep(db, NOW + timedelta(hours=1))
    second = core.sweep(db, NOW + timedelta(hours=1))
    assert first["expired_unanswered"] == 1 and sum(second.values()) == 0
    assert db.rows("commands")[0]["status"] == "done"


def test_an_audit_failure_never_undoes_or_blocks_the_action():
    db = new_db()
    db.fail_inserts["audit_log"] = RuntimeError("audit table down")
    row = request(db)
    assert row["status"] == "pending"
    done = core.decide(db, TENANT, uuid.UUID(row["id"]), approve=True, user_id=USER, now=NOW)
    assert done["status"] == "approved"
