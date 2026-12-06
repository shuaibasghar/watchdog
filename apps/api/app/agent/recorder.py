"""Saves a run and its steps, so every answer can be traced and its cost counted.

Writing the record must never break an answer: the agent is read-only, and an owner should still get
a reply if the database has a bad moment. A failure here is logged and the run goes on.
"""

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.agent.schemas import Outcome, TraceStep, Usage

log = logging.getLogger("watchdog.agent")

MAX_INPUT_LENGTH = 2000
MAX_REPLY_LENGTH = 4000
MAX_SUMMARY_LENGTH = 500
PROVIDERS = ("openai", "anthropic")


class RunRecorder:
    def __init__(self, db: Any, tenant_id: UUID, site_id: UUID, *, channel: str = "web", incident_id: UUID | None = None):
        self.db, self.tenant_id, self.site_id = db, tenant_id, site_id
        self.channel, self.incident_id = channel, incident_id
        self.run_id: str | None = None

    def start(self, question: str) -> str | None:
        try:
            row = (
                self.db.table("agent_runs")
                .insert(
                    {
                        "tenant_id": str(self.tenant_id),
                        "site_id": str(self.site_id),
                        "incident_id": str(self.incident_id) if self.incident_id else None,
                        "channel": self.channel,
                        "input": question[:MAX_INPUT_LENGTH],
                        "status": "running",
                        "started_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                .execute()
                .data[0]
            )
            self.run_id = row["id"]
        except Exception:
            log.exception("could not record the start of an agent run")
        return self.run_id

    def step(self, step: TraceStep) -> None:
        if self.run_id is None:
            return
        try:
            self.db.table("agent_steps").insert(
                {
                    "tenant_id": str(self.tenant_id),
                    "run_id": self.run_id,
                    "step_index": step.index,
                    "step_type": step.type,
                    "tool_name": step.tool,
                    "tool_args": step.args,
                    "result_summary": step.summary[:MAX_SUMMARY_LENGTH],
                    "duration_ms": step.duration_ms,
                }
            ).execute()
        except Exception:
            log.exception("could not record an agent step")

    def finish(
        self, outcome: Outcome, usage: Usage, cost_usd: float, error: str | None = None, reply: str | None = None,
        *, provider: str | None = None, model: str | None = None,
    ) -> None:
        if self.run_id is None:
            return
        # The database allows 'answered', 'unsure', 'refused', 'action_proposed', 'step_limit' and 'error' at
        # first; migration 0022 adds the rest. The status says whether the run itself worked.
        row: dict[str, Any] = {
            "status": "failed" if outcome == "error" else "completed",
            "outcome": outcome,
            "error": error[:500] if error else None,
            "reply": reply[:MAX_REPLY_LENGTH] if reply else None,
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "cost_usd": cost_usd,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        # Which model answered (migration 0049). Only sent when known, so a database without those columns still gets the rest.
        named = {k: v for k, v in (("provider", provider if provider in PROVIDERS else None), ("model", (model or "")[:80] or None)) if v}
        try:
            self.db.table("agent_runs").update({**row, **named}).eq("id", self.run_id).execute()
        except Exception:
            if not named:
                log.exception("could not record the end of an agent run")
                return
            try:  # an older database without the provider and model columns
                self.db.table("agent_runs").update(row).eq("id", self.run_id).execute()
            except Exception:
                log.exception("could not record the end of an agent run")
