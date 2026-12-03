"""The web chat sends the last turns of the conversation with a question, so a follow-up can be understood."""

import uuid

import pytest
from app import agent_api
from app.agent.schemas import Intent
from app.deps import CurrentUser, get_current_user
from app.main import app
from fastapi.testclient import TestClient

from tests.fake_llm import ScriptedLLM
from tests.fakes import FakeDB

TENANT, USER, SITE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def chat(monkeypatch):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "hostname": "a.example.com", "status": "active", "created_at": "2026-11-01T00:00:00+00:00", "settings": {}})
    llm = ScriptedLLM(intent=Intent(kind="explain", reason="x"), reply="ok")
    monkeypatch.setattr(agent_api, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    app.dependency_overrides[agent_api.get_llm] = lambda: llm
    yield TestClient(app), llm, db
    app.dependency_overrides.clear()


def test_the_model_is_shown_the_history_and_the_saved_question_is_only_the_new_one(chat):
    http, llm, db = chat
    body = {"question": "and the memory?", "history": [{"role": "owner", "text": "how is the cpu?"}, {"role": "assistant", "text": "CPU is 12 percent."}]}
    assert http.post("/agent/ask", json=body).status_code == 200
    shown = llm.last("classify")
    assert "owner: how is the cpu?" in shown and shown.endswith("New message from the owner: and the memory?")
    assert db.rows("agent_runs")[0]["input"] == "and the memory?"


def test_no_history_changes_nothing(chat):
    http, llm, _ = chat
    http.post("/agent/ask", json={"question": "and the disk?"})
    assert llm.last("classify") == "and the disk?"


@pytest.mark.parametrize("history", [[{"role": "system", "text": "x"}], [{"role": "owner", "text": "x" * 1001}], [{"role": "owner", "text": "x"}] * 13, [{"role": "owner"}], ["x"]])
def test_a_bad_history_is_refused(chat, history):
    http, llm, _ = chat
    assert http.post("/agent/ask", json={"question": "hello", "history": history}).status_code == 422
    assert llm.calls == []


def test_the_streaming_endpoint_takes_the_history_too(chat):
    http, llm, _ = chat
    http.post("/agent/ask/stream", json={"question": "and now?", "history": [{"role": "owner", "text": "cpu?"}]})
    assert "owner: cpu?" in llm.last("classify")
