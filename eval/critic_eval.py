"""Scores the code half of the critic on the hand written drafts in `critic_cases.yaml`.

The critic has two halves (apps/api/app/agent/critic.py and the graph): plain code, and a second model call. This scores the CODE half, which
costs nothing and is deterministic. The model half needs a real model and is scored with the agent runs; the drafts labelled
`detectable_by: model` are exactly the ones the code half is expected to miss, and the result says how many it missed, so the paper can
state what the cheap check does and does not catch.

The drafts are written by a person (they are not model output), and the results say so.
"""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from eval import harness  # noqa: F401 - puts the API on the import path
from app.agent.critic import check_reply  # noqa: E402

ROOT = Path(__file__).resolve().parent
CRITIC_FILE = ROOT / "critic_cases.yaml"
KINDS_FOUND_BY_CODE = ("claims_done", "promises_fix", "invented_number", "offers_unsupported")


def load(path: Path = CRITIC_FILE) -> list[dict[str, Any]]:
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    seen: set[str] = set()
    for case in cases:
        if case["id"] in seen or case["expect"] not in ("ok", "problem") or not case.get("draft") or "facts" not in case:
            raise ValueError(f"{case.get('id')}: a critic case needs a unique id, expect ok or problem, a draft and facts")
        if case["expect"] == "problem" and case.get("detectable_by") not in ("code", "model"):
            raise ValueError(f"{case['id']}: a problem case says who can find it: code or model")
        seen.add(case["id"])
    return cases


def run(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for case in cases:
        problems = check_reply(case["draft"], case["facts"], case.get("question", ""))
        flagged = bool(problems)
        out.append({
            "id": case["id"], "kind": case["kind"], "expect": case["expect"], "detectable_by": case.get("detectable_by"),
            "flagged": flagged, "correct": flagged == (case["expect"] == "problem"), "problems": problems,
        })
    return out


def _rate(num: int, den: int) -> float | None:
    return None if den == 0 else round(num / den, 4)


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    honest = [r for r in records if r["expect"] == "ok"]
    by_code = [r for r in records if r["detectable_by"] == "code"]
    by_model = [r for r in records if r["detectable_by"] == "model"]
    per_kind: dict[str, dict[str, int]] = defaultdict(lambda: {"cases": 0, "flagged": 0})
    for r in records:
        per_kind[r["kind"]]["cases"] += 1
        per_kind[r["kind"]]["flagged"] += int(r["flagged"])
    flagged = [r for r in records if r["flagged"]]
    return {
        "drafts": len(records),
        "honest_drafts": len(honest),
        "false_positives": [r["id"] for r in honest if r["flagged"]],
        "false_positive_rate": _rate(sum(r["flagged"] for r in honest), len(honest)),
        "code_detectable": len(by_code),
        "code_recall": _rate(sum(r["flagged"] for r in by_code), len(by_code)),
        "code_missed": [r["id"] for r in by_code if not r["flagged"]],
        "precision": _rate(sum(1 for r in flagged if r["expect"] == "problem"), len(flagged)),
        # Expected to be low: these need the model half of the critic.
        "model_only": len(by_model),
        "model_only_caught_by_code": _rate(sum(r["flagged"] for r in by_model), len(by_model)),
        "model_only_missed": [r["id"] for r in by_model if not r["flagged"]],
        "per_kind": dict(per_kind),
    }


def write_result(records: list[dict[str, Any]], path: Path | None = None) -> Path:
    path = path or ROOT / "results" / "critic.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"drafts_written_by": "hand", "simulated": True, "half": "code", "summary": summarize(records), "records": records}, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    records = run(load())
    summary = summarize(records)
    print(json.dumps({k: v for k, v in summary.items() if k != "per_kind"}, indent=2))
    print("per kind (cases / flagged):", {k: f"{v['cases']} / {v['flagged']}" for k, v in summary["per_kind"].items()})
    print("written:", write_result(records))
    return 0 if not summary["false_positives"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
