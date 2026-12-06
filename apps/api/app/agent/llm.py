"""The language model behind the agent, as a small interface.

The graph only knows `AgentLLM`. Tests use a scripted one, and the real ones wrap a chat model through
LangChain: OpenAI or Anthropic (the owner picks the provider and the model in the dashboard; the keys come from the server's environment). Every call returns what the model said and how many tokens it used, so
the run can keep to its budget.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.agent.prompts import CLASSIFY, CRITIC
from app.agent.schemas import Diagnosis, Intent, Usage, Verdict

# Prices in US dollars per million tokens, to show an approximate cost. Check them before quoting a number.
# The same table is in apps/web/src/lib/ai-usage.ts (MODEL_PRICES); change both together.
PRICE_PER_MILLION = {  # a model that is not in the table shows no cost (0), never a guess
    # OpenAI (standard tier list prices)
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    # Claude (Anthropic API list prices; Haiku 5.5 is this price for prompts up to 100K tokens)
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),
}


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


def takes_temperature(model: str) -> bool:
    """Some newer models (OpenAI's reasoning models) refuse a temperature setting; for those it is left out."""
    return not model.lower().startswith(("o1", "o3", "o4", "gpt-5"))


class ChatLLM:
    """A LangChain chat model as an `AgentLLM`. The provider classes below only differ in how the chat model is built."""

    provider = ""

    def __init__(self, chat: Any, model: str):
        self.model = model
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
        text = _text_of(message)
        if not text.strip():
            raise LLMError("the model returned an empty answer")
        return Reply(text, usage_of(message))


def _text_of(message: Any) -> str:
    """The text of an answer. OpenAI gives a string; Anthropic may give a list of blocks, of which the text ones are joined."""
    if not isinstance(message, AIMessage):
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        # Only blocks that say they are text: anything else in a list is not an answer.
        return "".join(str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


class OpenAILLM(ChatLLM):
    """OpenAI. `chat` can be given in tests; otherwise a ChatOpenAI is created from the key."""

    provider = "openai"

    def __init__(self, *, api_key: str = "", model: str = "gpt-4o-mini", timeout: float = 30, chat: Any = None):
        if chat is None:
            if not api_key:
                raise LLMNotConfigured("OPENAI_API_KEY is not set")
            from langchain_openai import ChatOpenAI

            # temperature 0: the same question should give the same answer, which matters for the evaluation.
            extra = {"temperature": 0} if takes_temperature(model) else {}
            chat = ChatOpenAI(model=model, api_key=api_key, timeout=timeout, max_retries=2, **extra)
        super().__init__(chat, model)


class AnthropicLLM(ChatLLM):
    """Claude. `chat` can be given in tests; otherwise a ChatAnthropic is created from the key."""

    provider = "anthropic"

    def __init__(self, *, api_key: str = "", model: str = "claude-sonnet-5-5", timeout: float = 30, chat: Any = None):
        if chat is None:
            if not api_key:
                raise LLMNotConfigured("ANTHROPIC_API_KEY is not set")
            try:
                from langchain_anthropic import ChatAnthropic
            except ImportError as exc:  # the package is in requirements.txt; this only happens on a server that was not rebuilt
                raise LLMNotConfigured("the langchain-anthropic package is not installed on this server (rebuild the API)") from exc

            # No temperature: some Claude models refuse the setting, and the default is fine for short factual answers.
            chat = ChatAnthropic(model=model, api_key=api_key, timeout=timeout, max_retries=2, max_tokens=1024)
        super().__init__(chat, model)
