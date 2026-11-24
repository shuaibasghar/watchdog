"""Stores the error lines a collector sends with a sample.

The lines are untrusted text from a customer's server (and, through it, from the internet). Each one is checked on its
own and a bad line is DROPPED, never an error: one odd line must not cost the sample its metrics, because the collector
would resend the whole sample for ever. The tenant and the site come from the token, never from the line. The text is
redacted and cleaned again here, whatever the collector already did, because a pattern missed there must not reach the
dashboard or the model.
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.redact import sanitize_log_line

log = logging.getLogger("watchdog.logs")

MAX_LINES = 100  # per sample; the collector sends at most 50
MAX_MESSAGE = 500
MAX_PATH = 300
MAX_AGE = timedelta(days=1)  # older lines are history the collector should not be replaying
MAX_AHEAD = timedelta(minutes=5)  # same allowance as for the sample time
LEVELS = {"debug", "info", "warning", "error", "critical"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
SOURCE = re.compile(r"^[a-z][a-z0-9_.-]{0,29}$")
METHOD = re.compile(r"^[A-Z]{3,10}$")


class LogLineIn(BaseModel):
    """One line as the collector sends it. Unknown fields are ignored, so a newer collector still works."""

    model_config = ConfigDict(extra="ignore")
    occurred_at: AwareDatetime
    source: str = Field(max_length=30)
    message: str
    level: str | None = None
    http_status: int | None = Field(None, ge=100, le=599)
    method: str | None = None
    path: str | None = None
    container_name: str | None = None


def clean_line_row(raw: Any, tenant_id: UUID, site_id: UUID, now: datetime) -> dict[str, Any] | None:
    """The row to store for one line, or None when the line is not acceptable."""
    try:
        line = LogLineIn.model_validate(raw)
    except ValidationError:
        return None
    if not SOURCE.match(line.source):
        return None
    if line.occurred_at > now + MAX_AHEAD or line.occurred_at < now - MAX_AGE:
        return None
    message = sanitize_log_line(line.message, MAX_MESSAGE)
    if not message:
        return None
    path = None
    if line.path:
        # The query string is where tokens and personal data end up.
        path = sanitize_log_line(line.path.split("?", 1)[0], MAX_PATH) or None
    level = (line.level or "").strip().lower()
    return {
        "tenant_id": str(tenant_id),
        "site_id": str(site_id),
        "occurred_at": line.occurred_at.isoformat(),
        "source": line.source,
        "container_name": line.container_name if line.container_name and NAME.match(line.container_name) else None,
        "level": level if level in LEVELS else None,
        "http_status": line.http_status,
        "method": line.method if line.method and METHOD.match(line.method) else None,
        "path": path,
        "message": message,
    }


def store_logs(db: Any, tenant_id: UUID, site_id: UUID, lines: list[Any], now: datetime | None = None) -> int:
    """Store the acceptable lines of one sample. Returns how many were stored."""
    now = now or datetime.now(timezone.utc)
    rows = [row for raw in lines[:MAX_LINES] if (row := clean_line_row(raw, tenant_id, site_id, now)) is not None]
    if rows:
        db.table("error_logs").insert(rows).execute()
    dropped = len(lines) - len(rows)
    if dropped:
        log.info("site %s: %d of %d log lines were not stored", site_id, dropped, len(lines))
    return len(rows)
