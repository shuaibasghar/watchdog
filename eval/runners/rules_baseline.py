"""B2: the rule engine alone, scored on the frozen cases.

Run from the repo root (needs the API's requirements installed):

    python -m eval.runners.rules_baseline --freeze          # once, before the real results
    python -m eval.runners.rules_baseline                   # the run that counts
    python -m eval.runners.rules_baseline --allow-unfrozen  # while developing (not a result)

Every fault is simulated, and the result file says so.
"""

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone

from eval.harness import (
    CASES_FILE,
    DEFAULT_THRESHOLDS,
    ROOT,
    fingerprint,
    freeze,
    frozen_state,
    load_cases,
    overall,
    run_rule_baseline,
)

RESULTS_DIR = ROOT / "results"


def fmt(pair: dict | None) -> str:
    return "-" if pair is None else f"{pair['mean']:.0f} +/- {pair['ci95']:.0f}"


def print_table(per_case: list[dict]) -> None:
    print(f"{'case':<5} {'name':<34} {'found':<6} {'exact':<6} {'time to detect (s)':<20} {'false alarms':<13} {'flaps':<6} {'time to clear (s)'}")
    for c in per_case:
        expected = c["expected_incident"]
        found = f"{c['detected_runs']}/{c['runs']}" if expected else "-"
        exact = f"{c['exact_runs']}/{c['runs']}" if expected else "-"
        print(
            f"{c['id']:<5} {c['name'][:34]:<34} {found:<6} {exact:<6} {fmt(c['ttd_s']):<20} "
            f"{c['false_alarms_mean']:<13.1f} {c['flaps_mean']:<6.1f} {fmt(c['ttr_s'])}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Score the rule engine (baseline B2) on the evaluation cases.")
    parser.add_argument("--freeze", action="store_true", help="lock the cases and scenario code with a hash, then stop")
    parser.add_argument("--allow-unfrozen", action="store_true", help="run even if the cases are not frozen (development only)")
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    parser.add_argument("--no-save", action="store_true", help="do not write a result file")
    args = parser.parse_args()

    if args.freeze:
        print(f"Frozen. sha256 {freeze()}\nCommit eval/cases.lock together with the cases. Changing a case later makes real runs refuse to start.")
        return 0

    state = frozen_state()
    if state != "frozen" and not args.allow_unfrozen:
        why = "the cases changed after they were frozen" if state == "changed" else "the cases are not frozen yet"
        print(f"Refusing to run: {why}. Freeze them with --freeze, or use --allow-unfrozen for a development run.")
        return 1

    settings, cases = load_cases()
    per_case = run_rule_baseline(cases, settings, only=set(args.only) if args.only else None)
    summary = overall(per_case)

    print_table(per_case)
    print("\nSIMULATED faults, system B2 (rule engine only), runs per case:", settings.runs, "| cases:", state)
    print(json.dumps(summary, indent=2))

    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = RESULTS_DIR / f"b2_rules_{stamp}.json"
        path.write_text(
            json.dumps(
                {
                    "system": "b2_rules_only",
                    "simulated": True,
                    "created_at": stamp,
                    "cases_state": state,
                    "cases_sha256": fingerprint(),
                    "interval_s": settings.interval_s,
                    "seeds": settings.seeds[: settings.runs],
                    "thresholds": asdict(DEFAULT_THRESHOLDS),
                    "summary": summary,
                    "cases": per_case,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print("saved", path.relative_to(ROOT.parent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
