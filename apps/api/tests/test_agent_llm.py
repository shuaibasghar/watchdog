from types import SimpleNamespace

import pytest
from app.agent.llm import (
    LLMError,
    LLMNotConfigured,
    OpenAILLM,
    estimate_cost_usd,
    usage_of,
)
from app.agent.schemas import Diagnosis, Intent, Usage
from langchain_core.messages import AIMessage, HumanMessage


class Runnable:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def invoke(self, messages):
        if self.error:
            raise self.error
        return self.result


class StubChat:
    """Just enough of a LangChain chat model to check how OpenAILLM uses it."""

    def __init__(self, *, structured=None, message=None, error=None):
        self.structured, self.message, self.error = structured, message, error
        self.bound_tools = None
        self.schema = None

    def with_structured_output(self, schema, include_raw=False):
        self.schema = schema
        assert include_raw is True  # the raw message carries the token counts
        return Runnable(self.structured, self.error)

    def bind_tools(self, tools):
        self.bound_tools = tools
        return Runnable(self.message, self.error)

    def invoke(self, messages):
        return Runnable(self.message, self.error).invoke(messages)


def raw(tokens=(10, 5)):
    return AIMessage(content="", usage_metadata={"input_tokens": tokens[0], "output_tokens": tokens[1], "total_tokens": sum(tokens)})


def test_it_needs_a_key_unless_a_chat_model_is_given():
    with pytest.raises(LLMNotConfigured):
        OpenAILLM(api_key="")
    assert OpenAILLM(chat=StubChat()).model == "gpt-4o-mini"


def test_classify_returns_the_parsed_intent_and_its_tokens():
    chat = StubChat(structured={"raw": raw((120, 30)), "parsed": Intent(kind="diagnose", reason="why"), "parsing_error": None})
    reply = OpenAILLM(chat=chat).classify("why is it down?")
    assert reply.value.kind == "diagnose" and reply.usage == Usage(120, 30) and chat.schema is Intent


def test_an_answer_in_the_wrong_shape_is_an_error_but_the_tokens_are_not_lost_track_of():
    chat = StubChat(structured={"raw": raw(), "parsed": None, "parsing_error": ValueError("x")})
    with pytest.raises(LLMError, match="structure"):
        OpenAILLM(chat=chat).classify("hi")


def test_a_failed_call_is_an_llm_error_that_does_not_leak_the_cause():
    chat = StubChat(error=RuntimeError("401 key sk-secret-abcdefghijkl invalid"))
    for call in (lambda m: m.classify("x"), lambda m: m.plan([HumanMessage("x")], []), lambda m: m.rank([], "r"), lambda m: m.write("q", "i")):
        with pytest.raises(LLMError) as info:
            call(OpenAILLM(chat=chat))
        assert "sk-secret" not in str(info.value) and "RuntimeError" in str(info.value)


def test_plan_binds_the_tools_and_returns_the_message_with_tool_calls():
    message = AIMessage(content="", tool_calls=[{"name": "get_status", "args": {}, "id": "1", "type": "tool_call"}],
                        usage_metadata={"input_tokens": 50, "output_tokens": 8, "total_tokens": 58})
    chat = StubChat(message=message)
    reply = OpenAILLM(chat=chat).plan([HumanMessage("x")], [{"type": "function"}])
    assert reply.value.tool_calls[0]["name"] == "get_status" and reply.usage == Usage(50, 8) and chat.bound_tools == [{"type": "function"}]


def test_rank_returns_a_diagnosis():
    chat = StubChat(structured={"raw": raw(), "parsed": Diagnosis(), "parsing_error": None})
    assert isinstance(OpenAILLM(chat=chat).rank([HumanMessage("x")], "rank").value, Diagnosis)


def test_write_returns_text_and_refuses_an_empty_or_non_text_answer():
    ok = StubChat(message=AIMessage(content="It is down.", usage_metadata={"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}))
    assert OpenAILLM(chat=ok).write("q", "i").value == "It is down."
    for content in ("", "   ", ["a", "b"]):
        with pytest.raises(LLMError):
            OpenAILLM(chat=StubChat(message=AIMessage(content=content))).write("q", "i")


def test_token_counts_default_to_zero_when_the_provider_gives_none():
    assert usage_of(AIMessage(content="x")) == Usage(0, 0)
    assert usage_of(None) == Usage(0, 0)
    # A provider object that reports a missing count as None (LangChain itself refuses to build one like that).
    assert usage_of(SimpleNamespace(usage_metadata={"input_tokens": None, "output_tokens": 4})) == Usage(0, 4)


def test_the_cost_estimate_uses_the_price_table_and_is_zero_for_an_unknown_model():
    assert estimate_cost_usd("gpt-4o-mini", Usage(1_000_000, 1_000_000)) == pytest.approx(0.75)
    assert estimate_cost_usd("gpt-4o-mini", Usage(0, 0)) == 0
    assert estimate_cost_usd("some-new-model", Usage(1000, 1000)) == 0
    # Claude models are priced too (they were saved with cost 0 before).
    assert estimate_cost_usd("claude-opus-5-5", Usage(1_000_000, 100_000)) == pytest.approx(6.0)
    assert estimate_cost_usd("claude-haiku-5-5", Usage(1_000_000, 1_000_000)) == pytest.approx(0.60)
    assert estimate_cost_usd("claude-sonnet-5-5", Usage(500_000, 50_000)) == pytest.approx(1.5)


def test_usage_adds_up():
    total = Usage(1, 2)
    total.add(Usage(10, 20))
    assert (total.prompt_tokens, total.completion_tokens, total.total) == (11, 22, 33)
