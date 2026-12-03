"""The shapes the agent works with: what the model must return, and what a run returns."""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.taxonomy import CAUSES

IntentKind = Literal["status", "diagnose", "ambiguous", "refuse", "action", "explain"]
Outcome = Literal["answered", "unsure", "refused", "clarify", "report_limit", "action_proposed", "step_limit", "budget", "error"]
Confidence = Literal["high", "medium", "low"]


ActionName = Literal[
    "restart_container", "restart_pm2_process", "redeploy", "rollback", "stop_container", "start_container", "stop_pm2_process", "start_pm2_process",
]
_ACTIONS = {"restart_container", "restart_pm2_process", "redeploy", "rollback", "stop_container", "start_container", "stop_pm2_process", "start_pm2_process"}


class Intent(BaseModel):
    """What the owner is asking for. The model fills this in; code decides what happens next."""

    model_config = ConfigDict(extra="ignore")
    kind: IntentKind
    clarifying_question: str | None = Field(None, max_length=300)
    reason: str = Field("", max_length=300)
    # Only for kind "action": what the owner wants and, if they said, on which container or process.
    action: ActionName | None = None
    target: str | None = Field(None, max_length=100)

    @field_validator("action", mode="before")
    @classmethod
    def known_action(cls, value: Any) -> Any:
        # A name outside the four allowed ones is dropped, not trusted and not an error: the code asks what is meant.
        return value if value in _ACTIONS else None


class Hypothesis(BaseModel):
    """One possible cause, with the evidence the model says supports it."""

    model_config = ConfigDict(extra="ignore")
    cause: str
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)
    explanation: str = Field("", max_length=400)

    @field_validator("cause")
    @classmethod
    def known_cause(cls, value: str) -> str:
        # A cause outside the list is kept as "other" rather than failing the whole answer.
        value = value.strip().lower()
        return value if value in CAUSES else "other"

    @field_validator("evidence_ids", mode="before")
    @classmethod
    def ids_as_text(cls, value: Any) -> list[str]:
        return [str(v).strip().upper() for v in value] if isinstance(value, list) else []


class Verdict(BaseModel):
    """What the critic says about a draft answer."""

    model_config = ConfigDict(extra="ignore")
    ok: bool
    problems: list[str] = Field(default_factory=list, max_length=4)


class Diagnosis(BaseModel):
    """The model's ranked guesses. The confidence gate decides whether they are good enough to show."""

    model_config = ConfigDict(extra="ignore")
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=3)
    missing_information: str | None = Field(None, max_length=300)


@dataclass(frozen=True)
class Cause:
    """A hypothesis that passed the gate, with its evidence checked against what the tools really returned."""

    cause: str
    explanation: str
    evidence_ids: tuple[str, ...]
    model_confidence: float


@dataclass(frozen=True)
class GateDecision:
    outcome: Literal["answered", "unsure", "report_limit"]
    confidence: Confidence | None
    causes: tuple[Cause, ...]  # the top two at most
    reason: str  # why, in plain words (also written to the trace)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: "Usage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens


@dataclass
class TraceStep:
    """One line of the trace panel: what the agent did and how it went."""

    index: int
    type: Literal["intent", "tool", "rank", "gate", "policy", "approval", "verify", "critic", "reply"]
    summary: str
    tool: str | None = None
    args: dict[str, Any] | None = None
    duration_ms: int = 0


@dataclass
class AgentResult:
    outcome: Outcome
    reply: str
    decision: GateDecision | None = None
    steps: list[TraceStep] = field(default_factory=list)
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    usage: Usage = field(default_factory=Usage)
    tool_calls: int = 0
    run_id: str | None = None
