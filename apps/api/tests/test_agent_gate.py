import pytest
from pydantic import ValidationError

from app.agent.gate import decide, decide_status
from app.agent.schemas import Diagnosis, Hypothesis, Intent
from app.agent.taxonomy import CAUSES
from tests.fake_llm import diagnosis


def ev(tool="get_status", ok=True, **data):
    return {"tool": tool, "ok": ok, "summary": f"{tool} summary", "data": data if ok else None, "error": None if ok else "failed"}


EVIDENCE = {"E1": ev(state="down"), "E2": ev("get_incidents", count=1), "E3": ev("get_metrics")}


def test_a_well_backed_confident_cause_is_high():
    decision = decide(diagnosis(("container_crash", 0.85, ["E1", "E2"])), EVIDENCE)
    assert decision.outcome == "answered" and decision.confidence == "high"


def test_high_needs_both_strong_confidence_and_two_pieces_of_evidence():
    assert decide(diagnosis(("container_crash", 0.79, ["E1", "E2"])), EVIDENCE).confidence == "medium"
    assert decide(diagnosis(("container_crash", 0.8, ["E1", "E2"])), EVIDENCE).confidence == "high"
    assert decide(diagnosis(("container_crash", 0.99, ["E1"])), EVIDENCE).confidence == "medium"
    # The same evidence cited twice is one piece.
    assert decide(diagnosis(("container_crash", 0.99, ["E1", "E1"])), EVIDENCE).confidence == "medium"


def test_the_threshold_for_giving_any_answer_is_sixty_percent():
    assert decide(diagnosis(("container_crash", 0.6, ["E1"])), EVIDENCE).outcome == "answered"
    assert decide(diagnosis(("container_crash", 0.59, ["E1"])), EVIDENCE).outcome == "unsure"


def test_two_causes_that_are_too_close_cannot_be_told_apart():
    close = decide(diagnosis(("slow_endpoint", 0.72, ["E1"]), ("runaway_process", 0.65, ["E3"])), EVIDENCE)
    assert close.outcome == "unsure" and len(close.causes) == 2  # both are still shown as the possibilities
    clear = decide(diagnosis(("slow_endpoint", 0.9, ["E1"]), ("runaway_process", 0.3, ["E3"])), EVIDENCE)
    assert clear.outcome == "answered" and [c.cause for c in clear.causes] == ["slow_endpoint", "runaway_process"]


def test_only_the_top_two_are_shown_and_order_does_not_matter():
    decision = decide(
        diagnosis(("traffic_spike", 0.1, ["E1"]), ("slow_endpoint", 0.9, ["E1"]), ("runaway_process", 0.3, ["E3"])), EVIDENCE
    )
    assert [c.cause for c in decision.causes] == ["slow_endpoint", "runaway_process"]


def test_evidence_that_does_not_exist_or_failed_does_not_support_anything():
    evidence = {"E1": ev(state="down"), "E2": ev("get_metrics", ok=False)}
    assert decide(diagnosis(("container_crash", 0.9, ["E2"])), evidence).outcome == "unsure"  # cites a failed tool
    assert decide(diagnosis(("container_crash", 0.9, ["E5"])), evidence).outcome == "unsure"  # cites nothing real
    mixed = decide(diagnosis(("container_crash", 0.9, ["E1", "E2", "E9"])), evidence)
    assert mixed.outcome == "answered" and mixed.causes[0].evidence_ids == ("E1",)


def test_a_cause_with_no_evidence_is_dropped_but_a_supported_one_still_wins():
    decision = decide(diagnosis(("database_down", 0.95, []), ("container_crash", 0.7, ["E1"])), EVIDENCE)
    assert decision.outcome == "answered" and decision.causes[0].cause == "container_crash"


def test_unknown_as_the_best_answer_is_unsure():
    assert decide(diagnosis(("unknown", 0.95, ["E1"])), EVIDENCE).outcome == "unsure"


def test_no_diagnosis_no_evidence_or_only_failed_evidence_is_unsure():
    assert decide(None, EVIDENCE).outcome == "unsure"
    assert decide(diagnosis(), EVIDENCE).outcome == "unsure"
    assert decide(diagnosis(("container_crash", 0.9, ["E1"])), {}).outcome == "unsure"
    assert decide(diagnosis(("container_crash", 0.9, ["E1"])), {"E1": ev(ok=False)}).outcome == "unsure"


def test_a_silent_collector_overrides_every_guess():
    silent = {"E1": ev(state="unknown")}
    decision = decide(diagnosis(("container_crash", 0.99, ["E1"])), silent)
    assert decision.outcome == "report_limit" and decision.confidence is None
    assert [c.cause for c in decision.causes] == ["collector_stopped"]
    assert decide(None, silent).outcome == "report_limit"  # even with no ranking at all


def test_a_failed_status_check_is_not_taken_as_a_silent_collector():
    assert decide(diagnosis(("container_crash", 0.9, ["E2"])), {"E1": ev(ok=False), "E2": ev("get_incidents")}).outcome == "answered"


def test_a_status_answer_needs_a_usable_tool_result():
    assert decide_status({"E1": ev(state="up")}).outcome == "answered"
    assert decide_status({"E1": ev(ok=False)}).outcome == "unsure"
    assert decide_status({}).outcome == "unsure"
    assert decide_status({"E1": ev(state="unknown")}).outcome == "report_limit"


# ---- what the model is allowed to return

def test_an_unknown_cause_name_becomes_other_instead_of_failing():
    assert Hypothesis(cause="Alien invasion", confidence=0.5).cause == "other"
    assert Hypothesis(cause="  CONTAINER_CRASH ", confidence=0.5).cause == "container_crash"
    assert all(Hypothesis(cause=c, confidence=0.5).cause == c for c in CAUSES)


def test_confidence_must_be_a_probability():
    for bad in (-0.1, 1.1):
        with pytest.raises(ValidationError):
            Hypothesis(cause="unknown", confidence=bad)


def test_evidence_ids_are_normalised_and_junk_is_ignored():
    assert Hypothesis(cause="unknown", confidence=0.5, evidence_ids=["e1", " E2 "]).evidence_ids == ["E1", "E2"]
    assert Hypothesis(cause="unknown", confidence=0.5, evidence_ids="E1").evidence_ids == []


def test_at_most_three_hypotheses_and_extra_fields_are_ignored():
    with pytest.raises(ValidationError):
        Diagnosis(hypotheses=[Hypothesis(cause="unknown", confidence=0.1)] * 4)
    assert Intent(kind="status", surprise="x").kind == "status"
    with pytest.raises(ValidationError):
        Intent(kind="run_shell")
