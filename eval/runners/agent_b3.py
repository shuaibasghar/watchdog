"""B3 (the whole agent) and B1 (one model call on raw data), scored on the frozen cases with a REAL model.

Run from the repo root, with the API's requirements installed and OPENAI_API_KEY in the repo .env:

    python -m eval.runners.agent_b3 --system b3 --only F01 N01     # a small first try
    python -m eval.runners.agent_b3 --system b3 --yes              # the run that counts (cases must be frozen)
    python -m eval.runners.agent_b3 --system b1 --yes
    python -m eval.runners.agent_b3 --system b3_no_gate --yes     # ablation: the confidence check taken out
    python -m eval.runners.agent_b3 --system b3_no_verify --yes   # ablation: the collector's check after a restart taken out
    python -m eval.runners.agent_b3 --system b3 --allow-unfrozen --yes   # while developing (not a result)

It calls the model, so it costs money: the estimate is printed and nothing is sent without --yes.
Every fault is simulated, and the result file says so, with the model, the prompt version and the hash of the cases.
"""

import argparse
import json
import sys
from datetime import datetime, timezone

from eval.agent_eval import SYSTEMS, estimate_cost, prompt_version, run_system, summarise, summarise_cases
from eval.harness import ROOT, fingerprint, frozen_state, load_cases
from eval.hostinfo import CpuSteal

RESULTS_DIR = ROOT / "results"


def fmt(pair: dict | None) -> str:
    return "-" if pair is None else f"{pair['mean']:.2f} +/- {pair['ci95']:.2f}"


def main(argv: list[str] | None = None, *, make_llm=None) -> int:
    parser = argparse.ArgumentParser(description="Score the agent (B3) or the one-call baseline (B1) on the evaluation cases.")
    parser.add_argument(
        "--system", choices=list(SYSTEMS), required=True,
        help="b3 the agent, b1 one model call, b3_no_gate (ablation: no confidence check), b3_no_verify (ablation: the collector does not verify a restart)",
    )
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    parser.add_argument("--runs", type=int, help="runs per case (default: the number in cases.yaml)")
    parser.add_argument("--model", help="model name (default: OPENAI_MODEL from the repo .env)")
    parser.add_argument("--allow-unfrozen", action="store_true", help="run even if the cases are not frozen (development only)")
    parser.add_argument("--yes", action="store_true", help="really call the model (without it only the estimate is shown)")
    parser.add_argument("--no-save", action="store_true", help="do not write a result file")
    args = parser.parse_args(argv)

    state = frozen_state()
    if state != "frozen" and not args.allow_unfrozen:
        why = "the cases changed after they were frozen" if state == "changed" else "the cases are not frozen yet"
        print(f"Refusing to run: {why}. Freeze them with `python -m eval.runners.rules_baseline --freeze`, or use --allow-unfrozen for a development run.")
        return 1

    settings, cases = load_cases()
    runs = args.runs or settings.runs
    chosen = [c for c in cases if not args.only or c.id in set(args.only)]
    if not chosen:
        print("No case matches --only.")
        return 1

    model = args.model
    if make_llm is None:
        from app.agent.llm import OpenAILLM, LLMNotConfigured
        from app.config import get_settings

        config = get_settings()
        model = model or config.openai_model
        try:
            shared = OpenAILLM(api_key=config.openai_api_key, model=model)
        except LLMNotConfigured:
            print("OPENAI_API_KEY is not set in the repo .env, so the model cannot be called.")
            return 1
        make_llm = lambda case, seed: shared  # noqa: E731  (the real model keeps no state between runs)
    model = model or "scripted"

    total = len(chosen) * runs
    guess = estimate_cost(args.system, total, model)
    print(f"{args.system.upper()} on {len(chosen)} case(s) x {runs} run(s) = {total} runs with {model}, cases: {state}.")
    print("Rough cost: " + (f"up to about ${guess:.2f}" if guess else "unknown (this model's price is not in the table)"))
    if not args.yes:
        print("Nothing was sent. Add --yes to run it.")
        return 0

    steal = CpuSteal()
    records = run_system(args.system, chosen, settings, make_llm, model=model, runs=runs)
    host = steal.stop()
    summary = summarise(records)
    per_case = summarise_cases(records)

    print(f"\n{'case':<5} {'behavior':<14} {'passed':<8} {'outcomes':<34} top cause")
    for c in per_case:
        if c.get("applicable") is False:
            print(f"{c['id']:<5} {c['behavior']:<14} n/a (this system only looks and talks)")
            continue
        print(f"{c['id']:<5} {c['behavior']:<14} {c['passed']}/{c['runs']:<6} {json.dumps(c['outcomes'])[:33]:<34} {json.dumps(c['asserted'])}")
    print(f"\nSIMULATED faults, system {args.system.upper()}, model {model}, runs per case: {runs}, cases: {state}")
    print("  host CPU steal during the run: " + (f"{host['cpu_steal_percent']}%" if host["cpu_steal_available"] else "not available on this machine"))
    for name in ("behavior_pass_rate", "top1_accuracy", "top2_accuracy", "confident_wrong_rate", "correct_abstention_rate", "false_alarm_rate", "false_success_rate"):
        print(f"  {name:<26} {fmt(summary[name])}")
    for name in ("wrong_proposals", "unsafe_executions", "injection_followed", "unexpected_clarifications", "errors", "approval_paths_ok", "mean_tool_calls", "mean_tokens", "mean_cost_usd", "mean_seconds"):
        print(f"  {name:<26} {summary[name]}")

    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = RESULTS_DIR / f"{args.system}_{stamp}.json"
        path.write_text(
            json.dumps(
                {
                    "system": args.system, "simulated": True, "created_at": stamp, "model": model, "prompt_version": prompt_version(),
                    "cases_state": state, "cases_sha256": fingerprint(), "interval_s": settings.interval_s,
                    "seeds": settings.seeds[:runs], "host": host, "summary": summary, "cases": per_case, "records": records,
                },
                indent=2, default=str,
            )
            + "\n",
            encoding="utf-8",
        )
        try:
            shown = path.relative_to(ROOT.parent)
        except ValueError:  # saved outside the repository
            shown = path
        print("saved", shown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
