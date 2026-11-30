"""What the collector says is out of date on the server (package updates, a restart waiting), kept on the site.

Untrusted like everything the collector sends: checked field by field, and anything that is not exactly what is expected means
NOTHING is stored (the sample still is). The tenant and the site come from the token.
"""

import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.redact import sanitize_log_line
from app.rules.engine import Evaluation, Finding

MAX_COUNT = 10_000
MAX_NAMES = 10
NAME = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,62}$")
MAX_OS = 60
INCIDENT_TYPE = "outdated_packages"
CRITICAL_AT = 10  # this many security updates waiting is more than a routine delay


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT else None


def clean_updates(raw: Any) -> dict[str, Any] | None:
    """The record to store, or None when the report is not exactly well formed."""
    if not isinstance(raw, dict):
        return None
    upgradable, security, reboot = _count(raw.get("upgradable")), _count(raw.get("security")), raw.get("reboot_required")
    packages = raw.get("packages", [])
    os_name = raw.get("os")
    if upgradable is None or security is None or security > upgradable or not isinstance(reboot, bool):
        return None
    if not isinstance(packages, list) or len(packages) > MAX_NAMES or not all(isinstance(p, str) and NAME.fullmatch(p) for p in packages):
        return None
    if os_name is not None and not isinstance(os_name, str):
        return None
    return {
        "upgradable": upgradable, "security": security, "reboot_required": reboot, "packages": packages,
        "os": sanitize_log_line(os_name, MAX_OS) if os_name else None,
    }


def store_updates(db: Any, tenant_id: UUID, site_id: UUID, raw: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """Keep the newest report of the site. Returns what was stored, or None when the report was refused."""
    record = clean_updates(raw)
    if record is None:
        return None
    db.table("site_updates").upsert(
        {"site_id": str(site_id), "tenant_id": str(tenant_id), **record, "reported_at": (now or datetime.now(timezone.utc)).isoformat()},
        on_conflict="site_id",
    ).execute()
    return record


def evaluate_updates(record: dict[str, Any]) -> Evaluation:
    """Security updates waiting are a problem to look at; none waiting closes it. Other updates are not an incident."""
    out = Evaluation()
    waiting, total = record["security"], record["upgradable"]
    if waiting > 0:
        restart = "; the server also needs a restart" if record["reboot_required"] else ""
        out.firing[INCIDENT_TYPE] = Finding(
            type=INCIDENT_TYPE,
            severity="critical" if waiting >= CRITICAL_AT else "warning",
            title=f"{waiting} security update{'s' if waiting != 1 else ''} waiting ({total} packages can be updated){restart}",
            evidence={"security": waiting, "upgradable": total, "reboot_required": record["reboot_required"], "packages": record["packages"], "os": record.get("os")},
        )
    else:
        out.clear.add(INCIDENT_TYPE)
    return out
