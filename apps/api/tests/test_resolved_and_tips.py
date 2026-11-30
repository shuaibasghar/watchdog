"""What was resolved and how, the tips, and the live state shown before an action is asked for."""

import uuid

from app.agent import taxonomy
from app.agent.graph import _facts, _template
from app.agent.schemas import GateDecision
from app.agent.propose import live_line, note_for, Proposal
from app.agent.schemas import Cause
from app.tools.registry import run_tool

from tests.test_tools import NOW, SITE, TENANT, add_incident, ago, ctx, db  # noqa: F401 - fixtures


def recent(ctx):
    result = run_tool(ctx, "get_incidents", {"which": "recent"})
    assert result.ok, result
    return result.data["incidents"]


def test_a_resolved_incident_says_it_ended_after_an_approved_action_that_ran(ctx, db):
    add_incident(db, "site_down", status="resolved", minutes_ago=30)
    incident = db.rows("incidents")[0]
    db.rows("commands").append({"id": str(uuid.uuid4()), "site_id": str(SITE), "tenant_id": str(TENANT), "incident_id": incident["id"], "action": "restart_container",
                                "target": "web", "status": "done", "requested_at": ago(20), "finished_at": ago(5)})
    [item] = recent(ctx)
    assert "approved action restart_container on web ran" in item["resolved_how"]
    assert item["lasted_minutes"] == 29 and item["tip"] == taxonomy.TYPE_TIPS["site_down"]


def test_an_action_that_ran_inside_the_incident_window_counts_even_without_a_link(ctx, db):
    add_incident(db, "high_cpu", status="resolved", minutes_ago=30)
    db.rows("commands").append({"id": str(uuid.uuid4()), "site_id": str(SITE), "tenant_id": str(TENANT), "incident_id": None, "action": "restart_container",
                                "target": "api", "status": "done", "requested_at": ago(10), "finished_at": ago(5)})
    assert "restart_container on api" in recent(ctx)[0]["resolved_how"]


def test_without_an_action_it_says_it_cleared_on_its_own_and_never_claims_a_fix(ctx, db):
    add_incident(db, "slow_response", status="resolved", minutes_ago=30)
    # A rejected or failed request is not how it ended.
    db.rows("commands").append({"id": str(uuid.uuid4()), "site_id": str(SITE), "tenant_id": str(TENANT), "incident_id": None, "action": "restart_container",
                                "target": "api", "status": "failed", "requested_at": ago(10), "finished_at": ago(5)})
    how = recent(ctx)[0]["resolved_how"]
    assert "no WatchDog action ran" in how and "on its own" in how


def test_an_open_incident_has_no_resolution_fields(ctx, db):
    add_incident(db, "site_down", status="open")
    assert "resolved_how" not in recent(ctx)[0]


def test_another_accounts_action_is_never_used(ctx, db):
    add_incident(db, "site_down", status="resolved", minutes_ago=30)
    db.rows("commands").append({"id": str(uuid.uuid4()), "site_id": str(uuid.uuid4()), "tenant_id": str(uuid.uuid4()), "incident_id": None, "action": "redeploy",
                                "target": "x", "status": "done", "requested_at": ago(10), "finished_at": ago(5)})
    assert "no WatchDog action ran" in recent(ctx)[0]["resolved_how"]


def test_every_cause_and_incident_type_has_a_tip_written_by_a_person():
    for cause in taxonomy.CAUSES:
        if cause not in taxonomy.NO_CAUSE and cause != "other":
            assert taxonomy.tip_for(cause), cause
    assert taxonomy.tip_for("unknown") is None and taxonomy.tip_for(None) is None
    for kind in ("site_down", "unreachable_outside", "disk_pressure", "ssl_expiry"):
        assert taxonomy.TYPE_TIPS[kind]


def decision(cause="container_crash"):
    return GateDecision(outcome="answered", reason="ok", confidence="high", causes=(Cause(cause=cause, explanation="It stopped.", evidence_ids=("E1",), model_confidence=0.9),))


def test_the_tip_goes_into_the_facts_and_the_plain_text_answer():
    assert "restart policy" in _facts("why down?", "answered", decision(), {})
    text = _template("answered", decision(), {}, None, note="")
    assert "Tip: " in text and "restart policy" in text


def test_the_request_note_asks_the_owner_a_question_and_does_not_promise():
    note = note_for(Proposal("id", "restart_container", "web", 10), None)
    assert "short question" in note and "may fix" in note and "not certain" in note and "Nothing has been done" in note


def test_the_live_state_of_a_target_comes_from_the_last_report(ctx, db):
    db.rows("site_services").append({"site_id": str(SITE), "tenant_id": str(TENANT), "name": "web", "state": "running", "uptime_seconds": 3 * 3600 + 120, "restarts": 2, "health": "healthy"})
    db.rows("site_services").append({"site_id": str(SITE), "tenant_id": str(TENANT), "name": "db", "state": "stopped", "uptime_seconds": None, "restarts": 0})
    assert live_line(ctx, "web") == "web is running for 3 h 2 min, health healthy, 2 restart(s) so far (as of the collector's last report)"
    assert live_line(ctx, "db").startswith("db is stopped")
    assert live_line(ctx, "unknown") == ""
