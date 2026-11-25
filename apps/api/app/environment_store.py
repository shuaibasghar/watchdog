"""What the collector says it found on the server (Docker or PM2, Caddy or Nginx), kept on the site for the dashboard.

Like everything the collector sends it is untrusted: it is checked field by field, and anything that is not exactly what is
expected means NOTHING is stored (the sample still is, so a strange value can never cost the collector its metrics). The
tenant and the site come from the token. The text of a hint is cleaned again here.
"""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.redact import sanitize_log_line

PROXIES = frozenset({"caddy", "nginx", "none", "unknown"})
MAX_HINTS = 5
MAX_HINT_LENGTH = 200
MAX_COUNT = 10_000


def _flag(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT else None


def clean_environment(raw: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """The record to store, or None when the report is not exactly well formed."""
    if not isinstance(raw, dict):
        return None
    docker, pm2 = _flag(raw.get("docker")), _flag(raw.get("pm2"))
    containers, processes = _count(raw.get("monitored_containers")), _count(raw.get("pm2_processes"))
    proxy = raw.get("proxy")
    hints_raw = raw.get("hints", [])
    if None in (docker, pm2, containers, processes) or not isinstance(proxy, str) or proxy not in PROXIES:
        return None
    if not isinstance(hints_raw, list) or len(hints_raw) > MAX_HINTS or not all(isinstance(h, str) for h in hints_raw):
        return None
    hints = [h for h in (sanitize_log_line(h, MAX_HINT_LENGTH) for h in hints_raw) if h]
    return {
        "docker": docker, "pm2": pm2, "monitored_containers": containers, "pm2_processes": processes, "proxy": proxy,
        "hints": hints, "seen_at": (now or datetime.now(timezone.utc)).isoformat(),
    }


def store_environment(db: Any, tenant_id: UUID, site_id: UUID, raw: Any, now: datetime | None = None) -> bool:
    """Keep the report on the site. Returns whether anything was stored."""
    record = clean_environment(raw, now)
    if record is None:
        return False
    db.table("sites").update({"environment": record}).eq("id", str(site_id)).eq("tenant_id", str(tenant_id)).execute()
    return True
