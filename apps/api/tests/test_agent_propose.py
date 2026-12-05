import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app.agent.graph import run_agent
from app.agent.llm import LLMError
from app.agent.propose import pick_target, restart_action_for
from app.agent.recorder import RunRecorder
from app.agent.schemas import Intent
from app.tools.base import ToolContext

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def ago(minutes=0, seconds=0):
    return (NOW - timedelta(minutes=minutes, seconds=seconds)).isoformat()


def make_db(*, actions=True, runtime="docker", targets=("web",)):
    db = FakeDB()
    key = "processes" if runtime == "pm2" else "containers"
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active",
                             "settings": {"runtime": runtime, "actions_enabled": actions, key: list(targets)}})
    db.rows("site_status").append({"site_id": str(SITE), "tenant_id": str(TENANT), "is_up": False, "cpu_percent": 8, "ram_percent": 48, "disk_percent": 71,
                                   "response_time_ms": None, "http_status": None, "updated_at": ago(seconds=10)})
    db.rows("incidents").append({"id": "inc-1", "site_id": str(SITE), "tenant_id": str(TENANT), "type": "site_down", "severity": "critical",
                                 "status": "open", "title": "Site is not answering", "evidence": {}, "opened_at": ago(14), "resolved_at": None})
    return db


def ctx(db):
    return ToolContext(db=db, tenant_id=TENANT, site_id=SITE, now=NOW)


def diagnose(db, cause="container_crash", confidence=0.9, question="Why is it down?", recorder=True, **llm_kwargs):
    llm_kwargs.setdefault("reply", "Asked for approval.")
    llm = ScriptedLLM(plans=[tool_call("get_status"), tool_call("get_incidents"), final()], ranking=diagnosis((cause, confidence, ["E1", "E2"])), **llm_kwargs)
    result = run_agent(question, ctx(db), llm, recorder=RunRecorder(db, TENANT, SITE) if recorder else None, site_name="Acme")
    return result, llm


def commands(db):
    return db.rows("commands")


def note_given_to_writer(llm):
    facts = json.loads(llm.last("write")[1].split("Facts:\n", 1)[1])
    return facts.get("note", "")


# ---- after a diagnosis

def test_a_crash_diagnosis_asks_the_owner_to_approve_a_restart_and_does_nothing_else():
    db = make_db()
    result, llm = diagnose(db)
    assert result.outcome == "action_proposed"
    [command] = commands(db)
    assert (command["action"], command["target"], command["status"]) == ("restart_container", "web", "pending")
    assert command["requested_by"] == "agent" and command["incident_id"] == "inc-1" and command["run_id"] == result.run_id
    assert command["params"] == {} and "container" in command["reason"].lower() and "E1, E2" in command["reason"]
    assert command["expires_at"] == (NOW + timedelta(minutes=15)).isoformat()
    note = note_given_to_writer(llm)
    assert "Nothing has been done" in note and "only runs if the owner approves" in note and "15 minutes" in note


def test_the_proposal_is_in_the_audit_log_and_the_trace():
    db = make_db()
    result, _ = diagnose(db)
    assert [(e["event"], e["actor"]) for e in db.rows("audit_log")] == [("proposed", "agent")]
    assert db.rows("audit_log")[0]["run_id"] == result.run_id and db.rows("audit_log")[0]["command_id"] == commands(db)[0]["id"]
    policy = [s for s in result.steps if s.type == "policy"]
    assert len(policy) == 1 and "asked the owner to approve restart_container on web" in policy[0].summary


def test_a_pm2_site_gets_a_pm2_restart():
    db = make_db(runtime="pm2", targets=("acme-api",))
    diagnose(db)
    assert (commands(db)[0]["action"], commands(db)[0]["target"]) == ("restart_pm2_process", "acme-api")


@pytest.mark.parametrize("cause", ["container_crash", "runaway_process", "memory_leak"])
def test_causes_a_restart_can_fix_get_a_request(cause):
    db = make_db()
    assert diagnose(db, cause)[0].outcome == "action_proposed" and len(commands(db)) == 1


@pytest.mark.parametrize("cause", ["database_down", "slow_endpoint", "log_growth", "traffic_spike", "redundant_polling", "other"])
def test_causes_a_restart_cannot_fix_get_no_request_and_no_policy_check(cause):
    db = make_db()
    result, _ = diagnose(db, cause)
    assert result.outcome == "answered" and commands(db) == [] and db.rows("audit_log") == []
    assert not [s for s in result.steps if s.type == "policy"]


def test_an_unsure_diagnosis_asks_for_nothing():
    db = make_db()
    result, _ = diagnose(db, "container_crash", 0.4)
    assert result.outcome == "unsure" and commands(db) == []


def test_a_silent_collector_asks_for_nothing_even_if_the_model_blames_a_crash():
    db = make_db()
    db.rows("site_status")[0]["updated_at"] = ago(minutes=30)
    result, _ = diagnose(db, "container_crash", 0.95)
    assert result.outcome == "report_limit" and commands(db) == []


def test_a_model_that_never_looked_cannot_cause_a_request():
    db = make_db()
    llm = ScriptedLLM(plans=[final("It is surely the container.")], ranking=diagnosis(("container_crash", 0.99, ["E1"])))
    assert run_agent("Why down?", ctx(db), llm, site_name="Acme").outcome == "unsure"
    assert commands(db) == []


# ---- when the rules say no

def test_with_actions_off_nothing_is_created_and_the_owner_is_told_why():
    db = make_db(actions=False)
    result, llm = diagnose(db)
    assert result.outcome == "answered" and commands(db) == []
    assert "switched off" in note_given_to_writer(llm) and "could not ask for an action" in note_given_to_writer(llm)
    assert [(e["event"], e["details"]["code"]) for e in db.rows("audit_log")] == [("refused", "actions_off")]


def test_with_several_allowed_targets_the_agent_does_not_guess_which():
    db = make_db(targets=("web", "worker"))
    result, llm = diagnose(db)
    assert result.outcome == "answered" and commands(db) == []
    assert "web, worker" in note_given_to_writer(llm) and "Tell me which one" in note_given_to_writer(llm)


def test_with_nothing_on_the_allowed_list_it_says_where_to_add_one():
    db = make_db(targets=())
    result, llm = diagnose(db)
    assert commands(db) == [] and "Settings" in note_given_to_writer(llm)


def test_a_request_already_waiting_is_not_made_again():
    db = make_db()
    diagnose(db)
    result, llm = diagnose(db, recorder=False)
    assert len(commands(db)) == 1 and result.outcome == "answered" and "already waiting" in note_given_to_writer(llm)


def test_a_database_failure_while_asking_does_not_break_the_answer():
    db = make_db()
    db.fail_inserts["commands"] = RuntimeError("database down")
    result, llm = diagnose(db)
    assert result.outcome == "answered" and "could not create the request" in note_given_to_writer(llm)


def test_if_the_writer_fails_the_plain_reply_still_says_what_was_asked_and_that_nothing_ran():
    db = make_db()
    result, _ = diagnose(db, reply=LLMError("down"))
    assert result.outcome == "action_proposed" and "Nothing has been done" in result.reply and "Likely cause" in result.reply


def test_the_request_is_still_made_and_explained_in_plain_words_when_the_budget_runs_out_before_the_reply():
    db = make_db()
    from app.agent.graph import MAX_TOKENS

    result, llm = diagnose(db, tokens=(MAX_TOKENS // 5, 0))  # 4 model calls reach the token budget; the writer is not called
    assert result.outcome == "action_proposed" and llm.count("write") == 0 and len(commands(db)) == 1
    assert "Nothing has been done" in result.reply


# ---- the owner asks in chat

def action_llm(**intent):
    return ScriptedLLM(intent=Intent(kind="action", reason="asks for an action", **intent), reply="I asked for your approval.")


def chat(db, question, llm):
    return run_agent(question, ctx(db), llm, recorder=RunRecorder(db, TENANT, SITE), site_name="Acme")


def test_a_chat_request_with_a_named_target_becomes_a_pending_request():
    db = make_db(targets=("web", "worker"))
    result = chat(db, "Restart the worker container", action_llm(action="restart_container", target="worker"))
    assert result.outcome == "action_proposed" and result.tool_calls == 0
    assert (commands(db)[0]["action"], commands(db)[0]["target"], commands(db)[0]["status"]) == ("restart_container", "worker", "pending")
    assert "owner asked in chat" in commands(db)[0]["reason"] and commands(db)[0]["incident_id"] is None


def test_without_a_named_target_the_only_allowed_one_is_used():
    db = make_db()
    chat(db, "Restart it", action_llm(action="restart_container"))
    assert commands(db)[0]["target"] == "web"


def test_without_a_named_target_and_several_allowed_the_agent_asks_which():
    db = make_db(targets=("web", "worker"))
    result = chat(db, "Restart it", action_llm(action="restart_container"))
    assert result.outcome == "clarify" and "web, worker" in result.reply and commands(db) == []


def test_any_container_can_be_asked_for_and_it_still_waits_for_the_owner():
    db = make_db()
    result = chat(db, "Restart the database container", action_llm(action="restart_container", target="db"))
    [command] = commands(db)
    assert result.outcome == "action_proposed" and (command["target"], command["status"]) == ("db", "pending")


@pytest.mark.parametrize("target", ["-rf", "../etc", "web; reboot", "$(id)", "a b"])
def test_a_target_that_looks_like_a_command_is_refused(target):
    db = make_db()
    chat(db, "Restart it", action_llm(action="restart_container", target=target))
    assert commands(db) == [] and db.rows("audit_log")[0]["details"]["code"] == "bad_target"


def test_the_models_container_word_on_a_pm2_site_becomes_the_pm2_action():
    # The site's runtime decides: "restart the container api" on a PM2 site is the PM2 process api (the policy still refuses a wrong runtime).
    db = make_db(runtime="pm2", targets=("api",))
    chat(db, "Restart the container", action_llm(action="restart_container", target="api"))
    assert [(c["action"], c["target"], c["status"]) for c in commands(db)] == [("restart_pm2_process", "api", "pending")]


@pytest.mark.parametrize("action,words", [("stop_container", "docker stop web"), ("start_container", "docker start web")])
def test_stop_and_start_asked_in_chat_become_pending_requests_that_say_what_they_run(action, words):
    db = make_db()
    result = chat(db, "web container band kar do", action_llm(action=action, target="web"))
    assert result.outcome == "action_proposed"
    assert [(c["action"], c["target"], c["status"]) for c in commands(db)] == [(action, "web", "pending")]
    assert f"`{words}`" in result.reply and "Nothing runs unless you approve" in result.reply


def test_stop_on_a_pm2_site_is_the_pm2_stop():
    db = make_db(runtime="pm2", targets=("api",))
    chat(db, "api stop karo", action_llm(action="stop_container", target="api"))
    assert [(c["action"], c["target"]) for c in commands(db)] == [("stop_pm2_process", "api")]


def test_a_short_name_finds_the_one_allowed_target_and_several_matches_get_a_question():
    db = make_db(targets=("shop-backend-1", "shop-frontend-1"))
    chat(db, "backend stop karo", action_llm(action="stop_container", target="backend"))
    assert [(c["action"], c["target"]) for c in commands(db)] == [("stop_container", "shop-backend-1")]
    db = make_db(targets=("shop-backend-1", "shop-frontend-1"))
    result = chat(db, "shop restart karo", action_llm(action="restart_container", target="shop"))
    assert result.outcome == "clarify" and commands(db) == [] and "shop-backend-1, shop-frontend-1" in result.reply


def test_stop_and_start_are_never_asked_for_after_a_diagnosis():
    from app.agent.propose import fix_action_for

    from app.agent.taxonomy import CAUSES

    assert {fix_action_for(c, r) for c in CAUSES for r in ("docker", "pm2")} <= {None, "restart_container", "restart_pm2_process", "rollback"}


def test_redeploy_and_rollback_can_be_asked_for_too_once_the_owner_turned_deploys_on():
    for name in ("redeploy", "rollback"):
        db = make_db()
        db.rows("sites")[0]["settings"]["deploys_enabled"] = True
        chat(db, f"Please {name}", action_llm(action=name))
        assert commands(db)[0]["action"] == name and commands(db)[0]["status"] == "pending"


def test_redeploy_and_rollback_are_refused_while_the_deploy_switch_is_off_even_with_actions_on():
    for name in ("redeploy", "rollback"):
        db = make_db(actions=True)
        db.rows("sites")[0]["settings"]["deploys_enabled"] = False
        chat(db, f"Please {name}", action_llm(action=name))
        assert commands(db) == [] and db.rows("audit_log")[0]["details"]["code"] == "deploys_off"


def test_an_action_the_model_invents_is_dropped_and_the_owner_is_asked():
    llm = ScriptedLLM(intent=Intent.model_validate({"kind": "action", "action": "delete_server", "target": "web"}))
    assert llm.intent.action is None
    db = make_db()
    result = chat(db, "Delete it", llm)
    assert result.outcome != "action_proposed" and commands(db) == []  # the agent looks; nothing is asked for by the model's made-up name


def test_a_chat_request_with_actions_off_is_explained_not_created():
    db = make_db(actions=False)
    llm = action_llm(action="restart_container", target="web")
    result = chat(db, "Restart it", llm)
    assert result.outcome == "answered" and commands(db) == [] and "switched off" in note_given_to_writer(llm)
    assert db.rows("audit_log")[0]["details"]["code"] == "actions_off"


# ---- pieces

def test_which_causes_map_to_which_restart():
    assert restart_action_for("container_crash", "docker") == "restart_container"
    assert restart_action_for("container_crash", "pm2") == "restart_pm2_process"
    assert restart_action_for("database_down", "docker") is None and restart_action_for("unknown", "pm2") is None


def test_picking_a_target():
    assert pick_target(("web",), None) == ("web", "")
    assert pick_target(("web", "w2"), " w2 ")[0] == "w2"
    assert pick_target((), None)[0] is None and pick_target(("a", "b"), None)[0] is None


def test_errors_after_a_deploy_ask_for_a_rollback_never_a_restart_and_nothing_else_does():
    from app.agent.propose import fix_action_for

    assert fix_action_for("error_spike", "docker") == "rollback" and fix_action_for("error_spike", "pm2") == "rollback"
    assert fix_action_for("container_crash", "docker") == "restart_container"
    assert fix_action_for("database_down", "docker") is None and fix_action_for("slow_endpoint", "docker") is None


def test_a_rollback_is_asked_for_after_an_error_spike_only_when_deploys_are_on_and_it_never_runs_by_itself():
    off = make_db()
    off.rows("sites")[0]["settings"]["deploys_enabled"] = False
    result, _ = diagnose(off, "error_spike")
    # Redeploy and rollback have their own switch: with it off nothing is asked and the owner is told why.
    assert commands(off) == [] and result.outcome == "answered"
    assert [s for s in result.steps if s.type == "policy" and "not asked" in s.summary]

    on = make_db()
    on.rows("sites")[0]["settings"]["deploys_enabled"] = True
    result, _ = diagnose(on, "error_spike")
    [command] = commands(on)
    assert (command["action"], command["target"], command["status"]) == ("rollback", "web", "pending")  # pending: it waits for the owner
    assert result.outcome == "action_proposed"
