"""POST /incidents/{id}/diagnose: the agent investigates an incident the rules opened, the run is kept with it and the diagnosis saved."""

import uuid

import pytest
from app import agent_api, incident_diagnose
from app.deps import CurrentUser, get_current_user
from app.main import app
from fastapi.testclient import TestClient

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.fakes import FakeDB
from tests.test_agent_api import SITE, TENANT, USER, add_down_status, add_site

OTHER_TENANT = uuid.uuid4()


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(agent_api, "get_supabase", lambda: fake)
    monkeypatch.setattr(incident_diagnose, "get_supabase", lambda: fake)
    return fake


def client_with(llm):
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    app.dependency_overrides[agent_api.get_llm] = lambda: llm
    return TestClient(app)


@pytest.fixture(autouse=True)
def clean():
    yield
    app.dependency_overrides.clear()


def incident_id(db):
    return next(i["id"] for i in db.rows("incidents"))


def test_the_agent_investigates_the_incident_and_its_diagnosis_and_run_are_kept_with_it(db):
    add_site(db)
    add_down_status(db)
    db.rows("incidents")[0]["evidence"] = {"limit_percent": 90, "values_percent": [99.8, 99.4]}
    llm = ScriptedLLM(plans=[tool_call("get_status"), final()], ranking=diagnosis(("container_crash", 0.9, ["E1"])), reply="The app crashed [E1].")
    r = client_with(llm).post(f"/incidents/{incident_id(db)}/diagnose")
    assert r.status_code == 200
    body = r.json()
    saved = db.rows("incidents")[0]["diagnosis"]
    assert saved == body["diagnosis"] and saved["likelyCause"] == "container_crash" and saved["confidence"] == "medium"
    assert saved["evidenceCount"] == 1 and saved["toolCalls"] == 1 and saved["reply"] == "The app crashed [E1]." and saved["runId"] == body["run_id"]
    [run] = db.rows("agent_runs")
    assert run["channel"] == "incident" and run["incident_id"] == incident_id(db) and run["site_id"] == str(SITE)
    # The question carries what the rule measured.
    assert "99.8" in run["input"] and "Site is not answering" in run["input"]


def test_with_weak_evidence_the_diagnosis_says_unsure_instead_of_guessing(db):
    add_site(db)
    add_down_status(db)
    llm = ScriptedLLM(plans=[tool_call("get_error_logs"), final()], ranking=diagnosis(("unknown", 0.5, ["E1"])), reply="Not sure.")
    saved = client_with(llm).post(f"/incidents/{incident_id(db)}/diagnose").json()["diagnosis"]
    assert saved["likelyCause"] is None and saved["confidence"] == "unsure"


def test_another_accounts_incident_is_not_found_and_nothing_runs(db):
    add_site(db, tenant=OTHER_TENANT)
    add_down_status(db, tenant=OTHER_TENANT)
    llm = ScriptedLLM(plans=[final()], ranking=diagnosis(), reply="x")
    assert client_with(llm).post(f"/incidents/{incident_id(db)}/diagnose").status_code == 404
    assert db.rows("agent_runs") == []
