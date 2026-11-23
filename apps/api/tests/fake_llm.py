"""A scripted stand-in for the language model, so the agent graph can be tested without a network or a key.

It also records what it was asked, so tests can check what the model was shown (and what it was not).
"""

from typing import Any

from langchain_core.messages import AIMessage

from app.agent.llm import LLMError, Reply
from app.agent.schemas import Diagnosis, Hypothesis, Intent, Usage


def tool_call(name: str, args: dict[str, Any] | None = None, id_: str | None = None) -> AIMessage:
    """A model turn that asks for one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args or {}, "id": id_ or f"call_{name}", "type": "tool_call"}])


def tool_calls(*calls: tuple[str, dict[str, Any]]) -> AIMessage:
    """A model turn that asks for several tools at once."""
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": f"call_{i}", "type": "tool_call"} for i, (n, a) in enumerate(calls)],
    )


def final(text: str = "I have enough.") -> AIMessage:
    """A model turn with no tool call: it is done looking."""
    return AIMessage(content=text)


def diagnosis(*hypotheses: tuple[str, float, list[str]], missing: str | None = None) -> Diagnosis:
    return Diagnosis(
        hypotheses=[Hypothesis(cause=c, confidence=conf, evidence_ids=ids, explanation=f"because of {c}") for c, conf, ids in hypotheses],
        missing_information=missing,
    )


class ScriptedLLM:
    """Plays back prepared answers. A value that is an Exception is raised instead of returned."""

    def __init__(
        self,
        *,
        intent: Intent | Exception | None = None,
        plans: list[AIMessage | Exception] | None = None,
        ranking: Diagnosis | Exception | None = None,
        reply: str | Exception = "Here is the answer.",
        tokens: tuple[int, int] = (100, 20),
    ):
        self.intent = intent if intent is not None else Intent(kind="diagnose", reason="asks why")
        self.plans = plans or [final()]
        self.ranking = ranking
        self.reply = reply
        self.tokens = Usage(*tokens)
        self.calls: list[tuple[str, Any]] = []

    def _usage(self) -> Usage:
        return Usage(self.tokens.prompt_tokens, self.tokens.completion_tokens)

    def classify(self, question: str) -> Reply:
        self.calls.append(("classify", question))
        if isinstance(self.intent, Exception):
            raise self.intent
        return Reply(self.intent, self._usage())

    def plan(self, messages: list[Any], tools: list[dict[str, Any]]) -> Reply:
        index = sum(1 for name, _ in self.calls if name == "plan")
        self.calls.append(("plan", list(messages)))
        step = self.plans[min(index, len(self.plans) - 1)]
        if isinstance(step, Exception):
            raise step
        return Reply(step, self._usage())

    def rank(self, messages: list[Any], instruction: str) -> Reply:
        self.calls.append(("rank", (list(messages), instruction)))
        if isinstance(self.ranking, Exception):
            raise self.ranking
        if self.ranking is None:
            raise LLMError("no ranking scripted")
        return Reply(self.ranking, self._usage())

    def write(self, question: str, instruction: str) -> Reply:
        self.calls.append(("write", (question, instruction)))
        if isinstance(self.reply, Exception):
            raise self.reply
        return Reply(self.reply, self._usage())

    def count(self, name: str) -> int:
        return sum(1 for n, _ in self.calls if n == name)

    def last(self, name: str) -> Any:
        return [payload for n, payload in self.calls if n == name][-1]
