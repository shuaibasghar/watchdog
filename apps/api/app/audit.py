"""The audit log: an append-only record of who asked for what, who decided, and what happened.

Written by the API with the service role (the dashboard can only read it). A failure to write is logged
and never raised: it must not undo or block the action it describes, but it is loud in the server log.
"""

import logging
from typing import Any
from uuid import UUID

from app.redact import redact

log = logging.getLogger("watchdog.audit")

# Who did it. Owners are written as "owner:<user id>".
AGENT = "agent"
COLLECTOR = "collector"
SYSTEM = "system"


def owner(user_id: UUID | str) -> str:
    return f"owner:{user_id}"


def _clean(value: Any, depth: int = 0) -> Any:
    """Details are free text from several places (agent reasons, collector output), so they are redacted."""
    if isinstance(value, str):
        return redact(value)[:1000]
    if depth >= 3:
        return None
    if isinstance(value, dict):
        return {str(k)[:60]: _clean(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v, depth + 1) for v in value[:20]]
    return value


def write(
    db: Any,
    tenant_id: UUID | str,
    site_id: UUID | str,
    event: str,
    actor: str,
    *,
    command_id: UUID | str | None = None,
    run_id: UUID | str | None = None,
    incident_id: UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    try:
        db.table("audit_log").insert(
            {
                "tenant_id": str(tenant_id),
                "site_id": str(site_id),
                "event": event,
                "actor": actor,
                "command_id": str(command_id) if command_id else None,
                "run_id": str(run_id) if run_id else None,
                "incident_id": str(incident_id) if incident_id else None,
                "details": _clean(details or {}),
            }
        ).execute()
    except Exception:
        log.exception("could not write the audit log: %s %s", event, command_id)
