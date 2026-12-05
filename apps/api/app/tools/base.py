"""What every read tool receives and returns.

Tools are plain functions the agent can call. They are read-only, their arguments are typed and
validated, and they never take a site or tenant id as an argument: both come from the context that
the code (not the model) builds, so the model cannot ask for another account's data.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

# Kept short: this goes into the trace panel and the `agent_steps.result_summary` column.
MAX_SUMMARY_LENGTH = 200


@dataclass(frozen=True)
class ToolContext:
    """Who the agent is acting for. Built by the code that starts a run."""

    db: Any
    tenant_id: UUID
    site_id: UUID
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # The agent run a request tool belongs to, so the requests it makes are sent to the owner with the answer.
    run_id: str | None = None


class ToolError(Exception):
    """A tool could not give an answer, for a reason the agent should be told about."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ToolResult:
    tool: str
    ok: bool
    data: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    summary: str = ""
    duration_ms: int = 0

    def for_model(self) -> dict[str, Any]:
        """What the model gets to read. A failure is an answer too: the agent says it could not look."""
        if self.ok:
            return {"tool": self.tool, "ok": True, "data": self.data}
        return {"tool": self.tool, "ok": False, "error": {"code": self.error_code, "message": self.error_message}}
