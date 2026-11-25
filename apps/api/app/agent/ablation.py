"""Parts of the agent taken out ON PURPOSE, so the evaluation can show what each one is worth.

FOR THE EVALUATION ONLY. Nothing in the API imports this module (a test checks that), so a request can never run an
ablated agent. The evaluation passes these in explicitly, by name, and the result file says which one was used.

`decide_without_confidence_check` is the confidence gate (gate.py) with its checks removed:
  - no minimum confidence, and no margin over the runner-up: the model's best guess is the answer;
  - no check that the evidence the model cites is real: invented evidence ids are kept;
  - "high" no longer needs two pieces of evidence.
What is kept, because it is not a confidence check: a silent collector is still reported as a limit (that is handling a
tool failure), an answer with no usable tool result is still not an answer, and when the model itself says the cause is
unknown the agent still says it does not know (that is the model abstaining, not the gate).
"""

from typing import Any

from app.agent.gate import HIGH_CONFIDENCE, collector_is_silent, decide
from app.agent.schemas import Cause, Confidence, Diagnosis, GateDecision
from app.agent.taxonomy import NO_CAUSE


def decide_without_confidence_check(diagnosis: Diagnosis | None, evidence: dict[str, dict[str, Any]]) -> GateDecision:
    if collector_is_silent(evidence):
        return decide(None, evidence)
    if not evidence or not any(e.get("ok") for e in evidence.values()):
        return GateDecision("unsure", None, (), "no tool gave a usable answer")
    if diagnosis is None or not diagnosis.hypotheses:
        return GateDecision("unsure", None, (), "the model named no cause")

    ranked = sorted(diagnosis.hypotheses, key=lambda h: h.confidence, reverse=True)
    causes = tuple(Cause(h.cause, h.explanation, tuple(dict.fromkeys(h.evidence_ids)), h.confidence) for h in ranked)
    top = causes[0]
    if top.cause in NO_CAUSE:
        return GateDecision("unsure", None, causes[:2], "the best answer was that the cause is unknown")
    confidence: Confidence = "high" if top.model_confidence >= HIGH_CONFIDENCE else "medium"
    return GateDecision("answered", confidence, causes[:2], f"{top.cause} was taken as given (no confidence check)")
