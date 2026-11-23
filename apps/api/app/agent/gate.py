"""The confidence gate: decides in code whether the model's diagnosis is good enough to give.

The model proposes causes and says how sure it is, but its own confidence is not trusted. A cause
only counts if it points at evidence that the tools really returned, and "high" needs more than
one piece of evidence. When the evidence is weak or two causes cannot be told apart, the answer is
"unsure", which is a result the agent is meant to give, not a failure.
"""

from typing import Any

from app.agent.schemas import Cause, Confidence, Diagnosis, GateDecision
from app.agent.taxonomy import NO_CAUSE

MIN_CONFIDENCE = 0.6  # below this the top cause is not given
HIGH_CONFIDENCE = 0.8
MIN_MARGIN = 0.15  # the best cause must beat the runner up by this much
HIGH_NEEDS_EVIDENCE = 2  # distinct pieces of evidence needed to say "high"


def _checked(diagnosis: Diagnosis, evidence: dict[str, dict[str, Any]]) -> list[Cause]:
    """Causes that cite real evidence, best first. Invented evidence ids are dropped, and so is a
    cause left with none, because a guess with nothing behind it is not a diagnosis."""
    causes = []
    for h in diagnosis.hypotheses:
        real = tuple(dict.fromkeys(i for i in h.evidence_ids if i in evidence and evidence[i].get("ok")))
        if real:
            causes.append(Cause(cause=h.cause, explanation=h.explanation, evidence_ids=real, model_confidence=h.confidence))
    return sorted(causes, key=lambda c: c.model_confidence, reverse=True)


def collector_is_silent(evidence: dict[str, dict[str, Any]]) -> bool:
    """True when a status check said the collector is not reporting, so the site cannot be seen."""
    for item in evidence.values():
        data = item.get("data") or {}
        if item.get("tool") == "get_status" and item.get("ok") and data.get("state") == "unknown":
            return True
    return False


def decide(diagnosis: Diagnosis | None, evidence: dict[str, dict[str, Any]]) -> GateDecision:
    # A silent collector means we cannot see the site. Whatever the model guessed, the honest answer
    # is that the site cannot be checked, not a diagnosis of a site we have no data for.
    if collector_is_silent(evidence):
        silent = tuple(i for i, e in evidence.items() if e.get("tool") == "get_status" and e.get("ok"))
        return GateDecision(
            outcome="report_limit",
            confidence=None,
            causes=(Cause("collector_stopped", "The collector is not reporting, so the site cannot be seen.", silent, 1.0),),
            reason="the collector is not reporting",
        )

    if not evidence or not any(e.get("ok") for e in evidence.values()):
        return GateDecision("unsure", None, (), "no tool gave a usable answer")
    if diagnosis is None or not diagnosis.hypotheses:
        return GateDecision("unsure", None, (), "the model named no cause")

    causes = _checked(diagnosis, evidence)
    if not causes:
        return GateDecision("unsure", None, (), "no cause was backed by evidence from the tools")

    top = causes[0]
    runner_up = causes[1] if len(causes) > 1 else None
    shown = tuple(causes[:2])

    if top.cause in NO_CAUSE:
        return GateDecision("unsure", None, shown, "the best answer was that the cause is unknown")
    if top.model_confidence < MIN_CONFIDENCE:
        return GateDecision("unsure", None, shown, f"the best cause was only {top.model_confidence:.0%} likely")
    if runner_up and top.model_confidence - runner_up.model_confidence < MIN_MARGIN:
        return GateDecision("unsure", None, shown, "two causes are too close to tell apart")

    confidence: Confidence = "high" if top.model_confidence >= HIGH_CONFIDENCE and len(top.evidence_ids) >= HIGH_NEEDS_EVIDENCE else "medium"
    return GateDecision("answered", confidence, shown, f"{top.cause} is backed by {len(top.evidence_ids)} piece(s) of evidence")


def decide_status(evidence: dict[str, dict[str, Any]]) -> GateDecision:
    """For a "how is it" question there is nothing to rank, only whether the answer rests on real tool results.

    A silent collector is still reported as a limit, and an answer with no usable tool result is not an answer.
    """
    if collector_is_silent(evidence):
        return decide(None, evidence)
    if any(e.get("ok") for e in evidence.values()):
        return GateDecision("answered", None, (), "answered from tool results")
    return GateDecision("unsure", None, (), "no tool gave a usable answer")
