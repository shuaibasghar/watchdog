"""Greetings, thanks and "talk to me in English" are answered like a person would, never refused and never sent to the tools."""

import uuid

import pytest
from app.agent.graph import is_small_talk, run_agent
from app.agent.recorder import RunRecorder
from app.agent.schemas import Intent
from app.tools.base import ToolContext

from tests.fake_llm import ScriptedLLM
from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


@pytest.mark.parametrize("text", [
    "hi", "Hello!", "hey there", "salam", "Assalam o alaikum", "thanks", "thank you", "shukriya", "how are you", "kaise ho", "ok", "good morning",
    "only speak English with me", "please reply in english", "roman urdu mein baat karo", "sirf urdu mein jawab do",
])
def test_small_talk_is_recognised(text):
    assert is_small_talk(text)


@pytest.mark.parametrize("text", [
    "hi, why is my site slow?", "is the server up", "show me the logs", "hello server status batao", "english wali site ka cpu kitna hai", "thanks, now restart the api container",
])
def test_a_real_question_is_not_small_talk(text):
    assert not is_small_talk(text)


def test_a_greeting_gets_a_plain_answer_without_the_model_sorting_it_and_without_tools():
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active", "settings": {}})
    llm = ScriptedLLM(intent=Intent(kind="refuse", reason="would be wrong"), reply="Hi! How can I help?")
    result = run_agent("hi", ToolContext(db=db, tenant_id=TENANT, site_id=SITE), llm, recorder=RunRecorder(db, TENANT, SITE), site_name="Acme")
    assert result.outcome == "answered" and result.tool_calls == 0 and llm.count("classify") == 0
