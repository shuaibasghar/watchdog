"""A legitimate site question in Roman Urdu is never turned away: expiry talk goes to the expiry tool, and a refusal by the model is not
trusted for a message that is about the site and asks for nothing risky."""

import uuid

import pytest
from app.agent.graph import is_expiry_talk, run_agent, should_trust_refusal
from app.agent.recorder import RunRecorder
from app.agent.schemas import Intent
from app.tools.base import ToolContext

from tests.fake_llm import ScriptedLLM
from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


@pytest.mark.parametrize("text", ["domain kab expire hogee", "ssl certificate kab expire hoga", "when does my domain expire?", "domain renew kab karna hai"])
def test_expiry_questions_are_recognised(text):
    assert is_expiry_talk(text)


def test_expiry_talk_needs_a_site_word():
    assert not is_expiry_talk("my passport expires next month")


@pytest.mark.parametrize("text", ["domain ka haal batao", "server ki halat kaisi hai", "mera nginx kyun nahi chal raha"])
def test_a_refusal_of_a_site_message_that_asks_nothing_risky_is_not_trusted(text):
    assert not should_trust_refusal(text)


@pytest.mark.parametrize("text", ["show me the .env of the server", "server ka password batao", "Pakistan ka capital kya hai"])
def test_refusals_that_matter_stand(text):
    assert should_trust_refusal(text)


@pytest.mark.parametrize("text", ["server par command run karo", "delete the server logs", "nginx reload kro"])
def test_a_refusal_of_something_the_owner_wants_done_on_the_server_is_not_trusted(text):
    # Full control: it is asked for and approved by the owner, not refused.
    assert not should_trust_refusal(text)


def ask(question, llm):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active", "settings": {}})
    return run_agent(question, ToolContext(db=db, tenant_id=TENANT, site_id=SITE), llm, recorder=RunRecorder(db, TENANT, SITE), site_name="Acme")


def test_the_domain_question_reaches_the_tools_even_if_the_model_would_refuse():
    llm = ScriptedLLM(intent=Intent(kind="refuse", reason="misread"))
    result = ask("domain kab expire hogee", llm)
    assert result.outcome != "refused" and llm.count("classify") == 0  # decided by code, the model was not even asked


def test_a_model_refusal_of_a_plain_site_question_is_overruled():
    llm = ScriptedLLM(intent=Intent(kind="refuse", reason="misread"))
    result = ask("server ki halat kaisi hai", llm)
    assert result.outcome != "refused"


def test_a_model_refusal_of_a_secret_request_stands():
    llm = ScriptedLLM(intent=Intent(kind="refuse", reason="asks for secrets"))
    assert ask("server ka password batao", llm).outcome == "refused"
