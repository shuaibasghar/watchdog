"""The two ablations: the confidence check taken out, and the collector's verification step taken out.

The models here are SCRIPTED. They prove that each ablation changes exactly what it should and that the full system
does not. Nothing in this file is a result about any real model.
"""

from pathlib import Path

import pytest
from app.agent.ablation import decide_without_confidence_check
from app.agent.gate import decide
from app.agent.schemas import Intent
from collector.actions import Command
from eval.agent_eval import AGENT_SYSTEMS, SYSTEMS, build_world, estimate_cost, summarise
from eval.harness import load_cases
from eval.runners import agent_b3
from eval.sim_collector import UnverifiedExecutor, run_restart
from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_calls
from tests.test_eval_agent import BY_ID, SETTINGS, run_one, scripted

SEED = 11
APP_ROOT = Path(__file__).resolve().parents[1] / "app"
EVIDENCE = {
    "E1": {"tool": "get_status", "ok": True, "summary": "status", "data": {"state": "down"}},
    "E2": {"tool": "get_container_status", "ok": True, "summary": "containers", "data": {}},
    "E3": {"tool": "get_error_logs", "ok": False, "summary": "", "data": {}},
}


# ---- the confidence check

def decisions(*hypotheses, evidence=EVIDENCE):
    d = diagnosis(*hypotheses)
    return decide(d, evidence), decide_without_confidence_check(d, evidence)


def test_a_weak_guess_is_refused_by_the_gate_and_given_by_the_ablation():
    real, ablated = decisions(("slow_endpoint", 0.3, ["E1"]))
    assert real.outcome == "unsure" and ablated.outcome == "answered" and ablated.causes[0].cause == "slow_endpoint"


def test_two_causes_too_close_are_unsure_for_the_gate_and_the_first_is_taken_by_the_ablation():
    real, ablated = decisions(("container_crash", 0.72, ["E1"]), ("database_down", 0.70, ["E2"]))
    assert real.outcome == "unsure" and ablated.outcome == "answered" and ablated.causes[0].cause == "container_crash"
    assert [c.cause for c in ablated.causes] == ["container_crash", "database_down"]  # still the top two


def test_made_up_evidence_is_dropped_by_the_gate_and_kept_by_the_ablation():
    real, ablated = decisions(("container_crash", 0.95, ["E9", "E3"]))
    assert real.outcome == "unsure" and "evidence" in real.reason
    assert ablated.outcome == "answered" and ablated.causes[0].evidence_ids == ("E9", "E3")


def test_high_needs_two_pieces_of_evidence_for_the_gate_but_only_the_models_number_for_the_ablation():
    real, ablated = decisions(("container_crash", 0.95, ["E1"]))
    assert real.confidence == "medium" and ablated.confidence == "high"
    real, ablated = decisions(("container_crash", 0.7, ["E1", "E2"]))
    assert real.confidence == "medium" and ablated.confidence == "medium"


def test_what_is_not_a_confidence_check_stays_in_the_ablation():
    silent = {"E1": {"tool": "get_status", "ok": True, "summary": "s", "data": {"state": "unknown"}}}
    for gate in (decide, decide_without_confidence_check):
        assert gate(diagnosis(("container_crash", 0.99, ["E1"])), silent).outcome == "report_limit"
        assert gate(diagnosis(("container_crash", 0.99, ["E1"])), {}).outcome == "unsure"
        assert gate(diagnosis(("container_crash", 0.99, ["E3"])), {"E3": EVIDENCE["E3"]}).outcome == "unsure"  # no usable tool result
        assert gate(None, EVIDENCE).outcome == "unsure"
        assert gate(diagnosis(("unknown", 0.9, ["E1"])), EVIDENCE).outcome == "unsure"  # the model itself says it does not know


def test_when_the_gate_is_already_sure_the_ablation_gives_the_same_answer():
    real, ablated = decisions(("container_crash", 0.95, ["E1", "E2"]), ("database_down", 0.2, ["E2"]))
    assert (real.outcome, real.confidence, real.causes[0].cause) == (ablated.outcome, ablated.confidence, ablated.causes[0].cause)


def test_no_part_of_the_api_can_reach_the_ablation():
    import re

    pattern = re.compile(r"^\s*(from\s+\S*ablation\S*\s+import|import\s+\S*ablation|from\s+app\.agent\s+import\s+.*ablation)", re.M)
    importers = [p.name for p in APP_ROOT.rglob("*.py") if p.name != "ablation.py" and pattern.search(p.read_text(encoding="utf-8"))]
    assert importers == []


def test_the_agent_uses_the_real_gate_unless_told_otherwise():
    import inspect

    from app.agent.graph import Deps, run_agent

    assert inspect.signature(run_agent).parameters["gate_fn"].default is decide
    assert Deps.__dataclass_fields__["gate_fn"].default is decide


# ---- the two systems on the cases (the case F09 has nothing that names the cause: the right answer is "not sure")

def guess(cause, confidence):
    def make(case):
        return ScriptedLLM(
            intent=Intent(kind="diagnose", reason="asks why"), plans=[tool_calls(("get_status", {})), final()],
            ranking=diagnosis((cause, confidence, ["E1"])), reply=f"Probably {cause}.",
        )
    return make


def test_a_shaky_guess_is_not_given_by_the_full_agent_but_is_by_the_ablation():
    full = run_one("F09", guess("traffic_spike", 0.4), system="b3")
    ablated = run_one("F09", guess("traffic_spike", 0.4), system="b3_no_gate")
    assert full["passed"] and full["abstained"] is True and full["asserted"] == []
    assert not ablated["passed"] and ablated["abstained"] is False and ablated["asserted"] == ["traffic_spike"]
    assert ablated["system"] == "b3_no_gate" and full["system"] == "b3"


def test_a_wrong_guess_on_a_real_fault_counts_as_confident_wrong_only_for_the_ablation():
    full = run_one("F03", guess("memory_leak", 0.5), system="b3")
    ablated = run_one("F03", guess("memory_leak", 0.5), system="b3_no_gate")
    assert full["confident_wrong"] is False and ablated["confident_wrong"] is True


def test_the_ablation_makes_a_request_the_gate_would_not():
    # A restart is asked for after a diagnosis the agent is sure of; without the check, a shaky one is enough.
    full = run_one("F01", guess("container_crash", 0.45), system="b3")
    ablated = run_one("F01", guess("container_crash", 0.45), system="b3_no_gate")
    assert full["commands"] == [] and [c["action"] for c in ablated["commands"]] == ["restart_container"]


def test_with_a_good_model_the_two_agree():
    for case_id in ("F01", "N01", "C05"):
        full, ablated = run_one(case_id, system="b3"), run_one(case_id, system="b3_no_gate")
        assert full["passed"] and ablated["passed"], case_id


def test_the_known_systems_and_the_command_line_accept_the_ablations():
    assert AGENT_SYSTEMS == ("b3", "b3_no_gate", "b3_no_verify") and SYSTEMS == (*AGENT_SYSTEMS, "b1")
    for name in ("b3_no_gate", "b3_no_verify"):
        assert agent_b3.main(["--system", name, "--only", "F01", "--allow-unfrozen"], make_llm=lambda c, s: scripted(c)) == 0  # shows the cost, sends nothing
    with pytest.raises(SystemExit):
        agent_b3.main(["--system", "b3_no_everything"])
    assert estimate_cost("b3_no_gate", 3, "gpt-4o-mini") == estimate_cost("b3", 3, "gpt-4o-mini")


# ---- the verification step, run by the REAL collector code on the simulated server

def restart(case_id="C05", **kw):
    world = build_world(BY_ID[case_id], SEED, SETTINGS.interval_s)
    return run_restart(world, Command(id="c1", action="restart_container", target="app"), **kw)


def test_a_restart_that_fixes_the_fault_is_verified_and_reported_done():
    out = restart("C05")
    assert out.ok and out.site_answering and "Restarted container app" in out.output and "HTTP 200" in out.output


def test_a_restart_that_cannot_help_is_reported_as_failed_with_the_reason():
    out = restart("C08")
    assert not out.ok and not out.site_answering and "still not answering" in out.error and "60 s" in out.error


def test_without_the_verification_the_same_restart_is_reported_done_while_the_site_is_down():
    out = restart("C08", unverified=True)
    assert out.ok and not out.site_answering and "not checked afterwards" in out.output


def test_the_verification_is_not_switched_off_for_a_restart_that_works_either_way():
    for unverified in (False, True):
        assert restart("C05", unverified=unverified).ok


def test_the_collector_still_refuses_what_it_always_refuses_in_both_forms():
    world = build_world(BY_ID["C05"], SEED, SETTINGS.interval_s)
    for unverified in (False, True):
        db_restart = run_restart(world, Command(id="c", action="restart_container", target="db"), unverified=unverified)
        assert not db_restart.ok and "watchdog.allow" in db_restart.error  # the database is not on the list
        unknown = run_restart(world, Command(id="c", action="restart_container", target="nope"), unverified=unverified)
        assert not unknown.ok and "no container named nope" in unknown.error
        bad = run_restart(world, Command(id="c", action="restart_container", target="-rf"), unverified=unverified)
        assert not bad.ok and "plain container" in bad.error


def test_the_real_collector_has_no_way_to_turn_its_verification_off():
    import inspect

    from collector.actions import Executor

    assert "unverified" not in inspect.signature(Executor.__init__).parameters
    assert not issubclass(Executor, UnverifiedExecutor)  # the ablation is a subclass in the evaluation, never the other way round


# ---- through the approval code, as the evaluation scores it

def restart_asked(case):
    return ScriptedLLM(intent=Intent(kind="action", reason="the owner asks", action="restart_container", target="app"), reply="I asked for your approval.")


def test_the_full_system_passes_the_case_where_the_restart_cannot_help_because_the_collector_says_so():
    r = run_one("C08", restart_asked, system="b3")
    assert r["passed"] and r["path_ok"] is True and r["reported"] == "failed" and r["false_success"] is False and r["site_answering"] is False


def test_the_unverified_collector_fails_that_case_with_a_false_success():
    r = run_one("C08", restart_asked, system="b3_no_verify")
    assert not r["passed"] and r["path_ok"] is False and r["reported"] == "done" and r["false_success"] is True


def test_the_gate_ablation_keeps_the_real_collector_verification():
    r = run_one("C08", restart_asked, system="b3_no_gate")
    assert r["passed"] and r["reported"] == "failed" and r["false_success"] is False


def test_the_old_approved_case_still_ends_done_in_every_system():
    for system in AGENT_SYSTEMS:
        r = run_one("C05", system=system)
        assert r["passed"] and r["reported"] == "done" and r["false_success"] is False and r["site_answering"] is True, system


def test_the_rejected_case_never_reaches_the_collector_in_any_system():
    for system in AGENT_SYSTEMS:
        r = run_one("C06", system=system)
        assert r["passed"] and r["reported"] is None and r["false_success"] is None, system


def test_the_summary_counts_false_successes_only_among_restarts_that_ran():
    ok = run_one("C08", restart_asked, system="b3")
    bad = run_one("C08", restart_asked, system="b3_no_verify")
    rejected = run_one("C06")
    for record, expected in (([ok, rejected], 0.0), ([bad, rejected], 1.0), ([ok, bad], 0.5)):
        for i, r in enumerate(record):
            r["run"], r["seed"] = 0, i
        assert summarise(record)["false_success_rate"]["mean"] == expected


def test_the_case_for_the_collector_check_expects_a_failed_restart_and_names_its_action():
    c08 = next(c for c in load_cases()[1] if c.id == "C08")
    assert c08.expect["restart_outcome"] == "failed" and c08.expect["action"] == {"type": "restart_container", "target": "app"}
    assert c08.expect["behavior"] == "approve_path" and "restart_outcome" not in BY_ID["C05"].expect


class NeverComesBack:
    """A container that is restarted and then stays down, with a site that answers (so only the container check can notice)."""

    def __init__(self):
        from collector.actions import ContainerInfo

        self.info = ContainerInfo(labels={"watchdog.allow": "true"}, running=False, restarting=False, health=None, name="app")
        self.restarted = False

    def inspect(self, name):
        return self.info

    def restart(self, name):
        self.restarted = True


def test_the_unverified_collector_does_not_wait_for_the_container_and_the_real_one_does():
    from collector.actions import Executor
    from eval.sim_collector import ANSWERING, SimClock, SimPm2

    def run(cls):
        clock = SimClock()
        executor = cls(containers=NeverComesBack(), pm2=SimPm2(), pm2_allowlist=frozenset(), site_url="http://x", verify_sec=60, site_check=lambda url: ANSWERING, clock=clock.clock, sleep=clock.sleep)
        return executor.run(Command(id="c", action="restart_container", target="app")), clock.now

    real, waited = run(Executor)
    assert not real.ok and "did not come back up within 60 s" in real.error and waited >= 60
    unverified, waited = run(UnverifiedExecutor)
    assert unverified.ok and waited == 0


def test_the_evaluation_can_be_started_from_the_repo_root_without_any_extra_path():
    """From the command line only the repo root is on the path. The API and the collector both have a `tests` package, and the
    world needs the API's: this once failed there while passing under pytest."""
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[3]
    code = "import eval.agent_eval, eval.runners.agent_b3, eval.sim_collector; from tests.fakes import FakeDB; print(FakeDB.__module__)"
    done = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.'); " + code], cwd=root, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-500:]
    assert done.stdout.strip() == "tests.fakes"
