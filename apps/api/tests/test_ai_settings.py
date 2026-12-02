"""The provider (OpenAI or Claude) and the model, chosen in the dashboard; the keys only ever come from the server's environment."""

import uuid

import pytest
from app import agent_api
from app import ai_settings as module
from app.agent.llm import AnthropicLLM, LLMNotConfigured, OpenAILLM, takes_temperature
from app.agent.schemas import Usage
from app.config import Settings
from app.deps import CurrentUser, get_current_user
from app.main import app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from tests.fakes import FakeDB

TENANT, USER = uuid.uuid4(), uuid.uuid4()


def settings(**kw):
    return Settings(_env_file=None, openai_api_key=kw.get("openai", ""), anthropic_api_key=kw.get("anthropic", ""), openai_model=kw.get("model", "gpt-4o-mini"))


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.rows("tenants").append({"id": str(TENANT), "name": "Acme", "ai_settings": None})
    monkeypatch.setattr(module, "get_supabase", lambda: fake)
    monkeypatch.setattr(module, "get_settings", lambda: settings(openai="sk-x", anthropic="sk-ant-x"))
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


def test_the_default_is_openai_with_the_servers_model(db):
    assert module.load(db, TENANT, settings(model="gpt-4.1")) == {"provider": "openai", "model": "gpt-4.1"}


@pytest.mark.parametrize("stored", [None, "x", 5, [], {}, {"provider": "grok", "model": "x"}, {"provider": "openai"}, {"provider": "openai", "model": ""}, {"provider": "openai", "model": "a b"}, {"provider": "openai", "model": "x" * 200}, {"provider": "openai", "model": "$(rm -rf)"}])
def test_a_stored_value_that_is_not_valid_is_ignored(db, stored):
    db.rows("tenants")[0]["ai_settings"] = stored
    assert module.load(db, TENANT, settings())["provider"] == "openai"


def test_the_endpoint_shows_the_choice_and_which_providers_have_a_key_but_never_a_key(db):
    r = TestClient(app).get("/settings/ai")
    body = r.json()
    assert r.status_code == 200 and body["provider"] == "openai"
    ids = {p["id"]: p for p in body["providers"]}
    assert ids["openai"]["configured"] and ids["anthropic"]["configured"] and "claude-sonnet-5-5" in ids["anthropic"]["models"]
    assert "sk-" not in r.text


def test_a_choice_is_stored_and_read_back_and_any_model_name_is_accepted(db):
    client = TestClient(app)
    r = client.put("/settings/ai", json={"provider": "anthropic", "model": "claude-some-new-model"})
    assert r.status_code == 200 and r.json()["provider"] == "anthropic"
    assert db.rows("tenants")[0]["ai_settings"] == {"provider": "anthropic", "model": "claude-some-new-model"}
    assert client.get("/settings/ai").json()["model"] == "claude-some-new-model"


def test_a_provider_without_a_key_on_the_server_is_refused_with_the_name_of_the_variable(db, monkeypatch):
    monkeypatch.setattr(module, "get_settings", lambda: settings(openai="sk-x"))
    r = TestClient(app).put("/settings/ai", json={"provider": "anthropic", "model": "claude-sonnet-5-5"})
    assert r.status_code == 409 and "ANTHROPIC_API_KEY" in r.json()["detail"]
    assert db.rows("tenants")[0]["ai_settings"] is None


@pytest.mark.parametrize("body", [{"provider": "grok", "model": "x"}, {"provider": "openai", "model": "bad name"}, {"provider": "openai", "model": ""}, {"provider": "openai", "model": "m", "api_key": "sk-1"}, {"model": "x"}])
def test_bad_input_is_refused_and_a_key_can_not_be_sent(db, body):
    assert TestClient(app).put("/settings/ai", json=body).status_code == 422


def test_the_model_is_built_for_the_chosen_provider_with_the_key_from_the_environment(monkeypatch):
    import sys
    import types

    s = settings(openai="sk-o", anthropic="sk-a")
    assert isinstance(module.build({"provider": "openai", "model": "gpt-4o"}, s), OpenAILLM)
    seen = {}

    class FakeChatAnthropic:  # stands in for langchain_anthropic, which is not installed on every machine that runs the tests
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setitem(sys.modules, "langchain_anthropic", types.SimpleNamespace(ChatAnthropic=FakeChatAnthropic))
    claude = module.build({"provider": "anthropic", "model": "claude-haiku-5-5"}, s)
    assert isinstance(claude, AnthropicLLM) and claude.model == "claude-haiku-5-5"
    assert seen["model"] == "claude-haiku-5-5" and seen["api_key"] == "sk-a" and "temperature" not in seen


def test_a_server_without_the_claude_package_says_so_clearly(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "langchain_anthropic", None)  # makes the import fail
    with pytest.raises(LLMNotConfigured, match="langchain-anthropic"):
        module.build({"provider": "anthropic", "model": "claude-sonnet-5-5"}, settings(anthropic="sk-a"))


def test_a_missing_key_is_a_clear_error_not_a_crash():
    with pytest.raises(LLMNotConfigured, match="ANTHROPIC_API_KEY"):
        module.build({"provider": "anthropic", "model": "claude-sonnet-5-5"}, settings(openai="sk-o"))
    with pytest.raises(LLMNotConfigured, match="OPENAI_API_KEY"):
        module.build({"provider": "openai", "model": "gpt-4o"}, settings(anthropic="sk-a"))


class Chat:
    def __init__(self, message):
        self.message = message

    def invoke(self, messages):
        return self.message


def test_claudes_list_of_blocks_is_read_as_text_and_tokens_are_counted():
    message = AIMessage(content=[{"type": "text", "text": "All good."}, {"type": "tool_use", "id": "1", "name": "x", "input": {}}, {"type": "text", "text": " Really."}], usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10})
    llm = AnthropicLLM(chat=Chat(message), model="claude-sonnet-5-5")
    out = llm.write("how is it", "instruction")
    assert out.value == "All good. Really." and out.usage == Usage(7, 3) and llm.model == "claude-sonnet-5-5" and llm.provider == "anthropic"


def test_models_that_refuse_a_temperature_get_none():
    assert takes_temperature("gpt-4o-mini") and takes_temperature("gpt-4.1")
    assert not takes_temperature("o3-mini") and not takes_temperature("gpt-5")


def test_the_real_model_is_for_the_account_and_a_replacement_is_called_as_it_is(db):
    assert agent_api.make_llm(lambda: "scripted", TENANT) == "scripted"
    with pytest.raises(LLMNotConfigured):  # no key in this test's environment for the default call without a tenant
        OpenAILLM(api_key="", model="x")
