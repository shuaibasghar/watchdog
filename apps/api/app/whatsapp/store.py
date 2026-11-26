"""What is kept about WhatsApp traffic (table wa_messages), and the 24 hour window computed from it."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from postgrest.exceptions import APIError

from app.redact import redact
from app.site_state import parse_timestamp

WINDOW = timedelta(hours=24)
UNIQUE_VIOLATION = "23505"
MAX_BODY = 2000
HISTORY_WINDOW = timedelta(hours=2)  # older turns are not shown to the model as the conversation
HISTORY_TURNS = 6


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def seen_before(db: Any, wa_message_id: str) -> bool:
    return bool(db.table("wa_messages").select("id").eq("wa_message_id", wa_message_id).limit(1).execute().data)


def record(
    db: Any, *, wa_message_id: str | None, tenant_id: UUID | str | None, phone: str, direction: str, body: str | None,
    message_type: str = "text", status: str | None = None, incident_id: str | None = None, now: datetime | None = None,
) -> bool:
    """Save one message. False when the same Meta message id was saved before (Meta delivers a webhook more than once)."""
    row = {
        "wa_message_id": wa_message_id or f"local-{uuid.uuid4()}", "tenant_id": str(tenant_id) if tenant_id else None, "phone": phone,
        "direction": direction, "message_type": message_type, "is_template": False, "body": redact(body)[:MAX_BODY] if body else None,
        "status": status, "incident_id": incident_id, "created_at": _now(now).isoformat(),
    }
    try:
        db.table("wa_messages").insert(row).execute()
    except APIError as exc:
        if exc.code == UNIQUE_VIOLATION:
            return False
        raise
    return True


def last_inbound_at(db: Any, phone: str) -> datetime | None:
    rows = db.table("wa_messages").select("created_at").eq("phone", phone).eq("direction", "in").order("created_at", desc=True).limit(1).execute().data
    return parse_timestamp(rows[0]["created_at"]) if rows else None


def window_closes_at(db: Any, phone: str, now: datetime | None = None) -> datetime | None:
    """When the free-text window of this number ends, or None when it is closed (or was never opened)."""
    last = last_inbound_at(db, phone)
    if last is None:
        return None
    end = last + WINDOW
    return end if end > _now(now) else None


def history(db: Any, phone: str, now: datetime | None = None) -> list[tuple[str, str]]:
    """The last few turns with this number, oldest first, as (owner|assistant, text). Alerts count as the assistant's turns."""
    since = _now(now) - HISTORY_WINDOW
    rows = db.table("wa_messages").select("direction,body,created_at,message_type").eq("phone", phone).order("created_at", desc=True).limit(HISTORY_TURNS * 2).execute().data
    turns = [("owner" if r["direction"] == "in" else "assistant", r["body"]) for r in rows if r.get("body") and parse_timestamp(r["created_at"]) >= since]
    return list(reversed(turns))[-HISTORY_TURNS:]
