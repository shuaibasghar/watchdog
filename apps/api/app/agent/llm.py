"""The language model behind the agent, as a small interface.

The graph only knows `AgentLLM`. Tests use a scripted one, and the real one wraps an OpenAI chat
model through LangChain. Every call returns what the model said and how many tokens it used, so
the run can keep to its budget.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.agent.prompts import CLASSIFY, CRITIC
from app.agent.schemas import Diagnosis, Intent, Usage, Verdict

# Prices in US dollars per million tokens, to show an approximate cost. Check them before quoting a number.
PRICE_PER_MILLION = {"gpt-4o-mini": (0.15, 0.60)}


class LLMError(Exception):
    """The model could not give a usable answer (network, bad output, or no key)."""


class LLMNotConfigured(LLMError):
    pass


@dataclass
class Reply:
    """A model answer plus the tokens it cost."""

    value: Any
    usage: Usage


class AgentLLM(Protocol):
    def classify(self, question: str) -> Reply: ...  # value: Intent

    def plan(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> Reply: ...  # value: AIMessage

    def rank(self, messages: list[BaseMessage], instruction: str) -> Reply: ...  # value: Diagnosis

    def write(self, question: str, instruction: str) -> Reply: ...  # value: str

    def review(self, draft: str, facts: str, question: str) -> Reply: ...  # value: Verdict


def usage_of(message: Any) -> Usage:
    """Token counts from a LangChain message, or zeros if the provider did not say."""
    meta = getattr(message, "usage_metadata", None) or {}
    return Usage(int(meta.get("input_tokens", 0) or 0), int(meta.get("output_tokens", 0) or 0))


def estimate_cost_usd(model: str, usage: Usage) -> float:
    """Approximate cost of a run. 0 for a model whose price is not in the table."""
    prices = PRICE_PER_MILLION.get(model)
    if not prices:
        return 0.0
    return round((usage.prompt_tokens * prices[0] + usage.completion_tokens * prices[1]) / 1_000_000, 6)


class OpenAILLM:
    """The real model. `chat` can be given in tests; otherwise a ChatOpenAI is created from the key."""

    def __init__(self, *, api_key: str = "", model: str = "gpt-4o-mini", timeout: float = 30, chat: Any = None):
        self.model = model
        if chat is None:
            if not api_key:
                raise LLMNotConfigured("OPENAI_API_KEY is not set")
            from langchain_openai import ChatOpenAI

            # temperature 0: the same question should give the same answer, which matters for the evaluation.
            chat = ChatOpenAI(model=model, api_key=api_key, temperature=0, timeout=timeout, max_retries=2)
        self._chat = chat

    def _structured(self, schema: type, messages: list[BaseMessage]) -> Reply:
        try:
            out = self._chat.with_structured_output(schema, include_raw=True).invoke(messages)
        except Exception as exc:
            raise LLMError(f"the model call failed: {type(exc).__name__}") from exc
        parsed = out.get("parsed")
        if parsed is None:
            # The model answered, but not in the requested shape. The tokens were still spent.
            raise LLMError("the model did not return the requested structure")
        return Reply(parsed, usage_of(out.get("raw")))

    def classify(self, question: str) -> Reply:
        return self._structured(Intent, [SystemMessage(CLASSIFY), HumanMessage(question)])

    def plan(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> Reply:
        try:
            message = self._chat.bind_tools(tools).invoke(messages)
        except Exception as exc:
            raise LLMError(f"the model call failed: {type(exc).__name__}") from exc
        return Reply(message, usage_of(message))

    def rank(self, messages: list[BaseMessage], instruction: str) -> Reply:
        return self._structured(Diagnosis, [*messages, HumanMessage(instruction)])

    def review(self, draft: str, facts: str, question: str) -> Reply:
        return self._structured(Verdict, [SystemMessage(CRITIC), HumanMessage(f"QUESTION:\n{question}\n\nFACTS:\n{facts}\n\nDRAFT:\n{draft}")])

    def write(self, question: str, instruction: str) -> Reply:
        try:
            message = self._chat.invoke([SystemMessage(instruction), HumanMessage(question)])
        except Exception as exc:
            raise LLMError(f"the model call failed: {type(exc).__name__}") from exc
        text = message.content if isinstance(message, AIMessage) and isinstance(message.content, str) else ""
        if not text.strip():
            raise LLMError("the model returned an empty answer")
        return Reply(text, usage_of(message))
