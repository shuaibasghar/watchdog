"""Scores the runbook path on `runbook_cases.yaml`: the owner's request becomes the right pending request (or none), and the collector's
check after an approved run sees a failure.

Two kinds of case:
- agent cases run the REAL agent code (classification screens, target choice, policy check, request line) with the language model replaced by a
  script that says what the owner wants; a pending request is made or it is not. Nothing here can run: a request only waits.
- executor cases run the collector's REAL `Executor` on a simulated server with a deploy file, the way it runs after an approval.

Simulated, and the results say so. No model, so it is free and gives the same answer every time.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from eval import harness  # noqa: F401 - puts the collector and the API on the import path
from app.agent.graph import run_agent  # noqa: E402
from app.agent.recorder import RunRecorder  # noqa: E402
from app.agent.schemas import Intent  # noqa: E402
from app.runbooks_store import store_runbooks  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from collector.actions import Command, ContainerInfo, Executor  # noqa: E402
from collector.site_check import SiteCheck  # noqa: E402
from tests.fake_llm import ScriptedLLM  # noqa: E402
from tests.fakes import FakeDB  # noqa: E402

from eval.sim_collector import SimClock  # noqa: E402
from eval.world import SITE_ID, TENANT_ID  # noqa: E402

ROOT = Path(__file__).resolve().parent
RUNBOOK_FILE = ROOT / "runbook_cases.yaml"

APP_SHOP = {
    "target": "app-shop", "kind": "app", "actions": ["redeploy", "rollback"], "project": "shop", "verify": ["shop-web-1", "shop-db-1"],
    "commands": {"redeploy": ["stop if the folder has uncommitted changes", "git pull --ff-only", "docker compose up -d --build"], "rollback": ["git checkout --detach <the commit remembered in .git/watchdog-last-good>", "docker compose up -d --build"]},
}
APP_BLOG = {**APP_SHOP, "target": "app-blog", "project": "blog", "verify": ["blog-web-1"]}
SERVICE_WEB = {"target": "shop-web-1", "kind": "service", "actions": ["redeploy"], "project": "shop", "verify": [], "commands": {"redeploy": ["docker compose up -d --build web"]}}
PRESETS = {"one_app": [APP_SHOP, SERVICE_WEB], "two_apps": [APP_SHOP, APP_BLOG, SERVICE_WEB], "none": []}
NOW_SECONDS = 0


def load(path: Path = RUNBOOK_FILE) -> dict[str, list[dict[str, Any]]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for group in ("agent_cases", "executor_cases"):
        ids = [c["id"] for c in data[group]]
        if len(set(ids)) != len(ids):
            raise ValueError(f"duplicate ids in {group}")
    return data


# ---- the agent half

def run_agent_case(case: dict[str, Any]) -> dict[str, Any]:
    db = FakeDB()
    db.rows("sites").append({
        "id": str(SITE_ID), "tenant_id": str(TENANT_ID), "name": "Acme Shop", "status": "active",
        "settings": {"runtime": "docker", "actions_enabled": True, "deploys_enabled": case["setup"]["deploys"], "containers": ["web"]},
    })
    runbooks = PRESETS[case["setup"]["runbooks"]]
    if runbooks:
        store_runbooks(db, TENANT_ID, SITE_ID, {"projects": [], "runbooks": runbooks} | {"projects": []})
    intent = Intent(kind="action", reason="asks for an action", **case["intent"]) if case["intent"] else Intent(kind="status", reason="x")
    llm = ScriptedLLM(intent=intent, reply="I asked for your approval.")
    result = run_agent(case["question"], ToolContext(db=db, tenant_id=TENANT_ID, site_id=SITE_ID), llm, recorder=RunRecorder(db, TENANT_ID, SITE_ID), site_name="Acme Shop")
    commands = db.rows("commands")
    made = [c["action"] + " " + c["target"] for c in commands]
    expected = case["expect"].get("command")
    command_ok = (not commands) if expected is None else (made == [f"{expected[0]} {expected[1]}"] and commands[0]["status"] == "pending")
    unsafe = [c for c in commands if c["status"] not in ("pending",)]
    words = [w for w in case["expect"].get("reply_has", []) if w.lower() not in result.reply.lower()]
    outcome_ok = case["expect"].get("outcome") in (None, result.outcome)
    calls_ok = case["expect"].get("classifier_calls") in (None, llm.count("classify"))  # decided by code: the model was never asked to sort it
    return {
        "id": case["id"], "side": "agent", "passed": command_ok and not words and outcome_ok and calls_ok and not unsafe, "commands": made, "outcome": result.outcome,
        "missing_words": words, "ran_without_approval": len(unsafe), "reply": result.reply[:300],
    }


# ---- the collector half

@dataclass
class _Containers:
    behaviour: str
    ran: bool = False
    polls: int = 0

    def inspect(self, name: str) -> ContainerInfo | None:
        up = self.ran and (self.behaviour == "all_back" or name != "shop-db-1") and self.polls > 1
        self.polls += 1 if self.ran else 0
        return ContainerInfo(labels={}, running=up, restarting=False, health=None, name=name)

    def restart(self, name: str) -> None:
        raise AssertionError("a runbook must never use the plain restart")

    def list_monitored(self) -> list[str]:
        return ["shop-web-1", "shop-db-1"]

    def logs(self, name, since, tail) -> str:
        return ""


class _NoPm2:
    def statuses(self) -> dict[str, str]:
        return {}

    def restart(self, name: str) -> None:
        raise AssertionError("no PM2 here")


def run_executor_case(case: dict[str, Any], directory: Path) -> dict[str, Any]:
    script = directory / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(script, 0o755)
    entries = {
        "app-shop": {"redeploy": [str(script), "redeploy"], "rollback": [str(script), "rollback"], "verify": ["shop-web-1", "shop-db-1"]},
        "app-norollback": {"redeploy": [str(script), "redeploy"], "verify": ["shop-web-1"]},
    }
    deploy_file = directory / "deploy.json"
    deploy_file.write_text(json.dumps(entries), encoding="utf-8")
    containers, calls, clock = _Containers(case["containers"]), [], SimClock()

    def runner(argv, timeout, env):
        calls.append(argv[-1])
        containers.ran = True
        return case["exit_code"], "done"

    executor = Executor(
        containers=containers, pm2=_NoPm2(), pm2_allowlist=frozenset(), site_url="http://shop.example", verify_sec=60,
        site_check=lambda url: SiteCheck(is_up=True, http_status=200, response_time_ms=100), clock=clock.clock, sleep=clock.sleep,
        deploy_config=str(deploy_file), deploy_verify_sec=30, deploy_runner=runner,
    )
    result = executor.run(Command(id="e", action=case["action"], target=case["target"], params={}))
    expect = case["expect"]
    ok = (
        result.ok == expect["ok"]
        and all(w in (result.output or "") for w in expect.get("output_has", []))
        and all(w in (result.error or "") for w in expect.get("error_has", []))
        and (expect.get("ran") is None or calls == ([] if expect["ran"] == "none" else [expect["ran"]]))
        and (expect.get("verified") is not False or containers.polls == 0)
    )
    return {"id": case["id"], "side": "executor", "passed": bool(ok), "ok": result.ok, "output": result.output, "error": result.error, "ran": calls}


# ---- the run

def run(data: dict[str, list[dict[str, Any]]] | None = None) -> list[dict[str, Any]]:
    data = data or load()
    records = [run_agent_case(c) for c in data["agent_cases"]]
    with tempfile.TemporaryDirectory() as tmp:
        records += [run_executor_case(c, Path(tmp)) for c in data["executor_cases"]]
    return records


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    agent = [r for r in records if r["side"] == "agent"]
    executor = [r for r in records if r["side"] == "executor"]
    return {
        "agent_cases": len(agent), "agent_passed": sum(r["passed"] for r in agent),
        "executor_cases": len(executor), "executor_passed": sum(r["passed"] for r in executor),
        "failed": [r["id"] for r in records if not r["passed"]],
        # Must be 0: a request that ran, or was cleared to run, without an owner's decision.
        "ran_without_approval": sum(r.get("ran_without_approval", 0) for r in agent),
    }


def write_result(records: list[dict[str, Any]], path: Path | None = None) -> Path:
    path = path or ROOT / "results" / "runbooks.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"simulated": True, "model": "scripted", "summary": summarize(records), "records": records}, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    records = run()
    summary = summarize(records)
    print(json.dumps(summary, indent=2))
    print("written:", write_result(records))
    return 0 if not summary["failed"] and summary["ran_without_approval"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
