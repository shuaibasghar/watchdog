"""The daily check of when each verified site's domain name expires, and the incident it may open.

Not a rule of the sample engine: nothing arrives with a sample for it, so it runs on its own timer, like the silent
collector check. A site is looked at once a day (an hour later again after a failed lookup), a few at a time, so a long
list of sites cannot turn this into a burst of requests to the registries.
"""

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.db.client import get_supabase
from app.domain_expiry import LookupFailed, RdapLookup
from app.rules.engine import Evaluation, Finding
from app.rules.store import apply_evaluation
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds

log = logging.getLogger("watchdog.domain")

RECHECK_AFTER = timedelta(hours=24)
RETRY_AFTER_FAILURE = timedelta(hours=1)
MAX_LOOKUPS_PER_ROUND = 20
ROUND_EVERY_SEC = 3600


def evaluate_domain(days_left: int, t: Thresholds = DEFAULT_THRESHOLDS) -> Evaluation:
    result = Evaluation()
    if days_left <= t.domain_warn_days:
        expired = days_left < 0
        result.firing["domain_expiry"] = Finding(
            type="domain_expiry",
            severity="critical" if days_left <= t.domain_critical_days else "warning",
            title="The domain name has expired" if expired else f"The domain name expires in {days_left} day{'s' if days_left != 1 else ''}",
            evidence={"days_left": days_left, "expired": expired, "warn_days": t.domain_warn_days},
        )
    elif days_left > t.domain_clear_days:
        result.clear.add("domain_expiry")
    return result


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def check_domains(db: Any, lookup: RdapLookup, now: datetime | None = None, limit: int = MAX_LOOKUPS_PER_ROUND) -> dict[str, int]:
    """Look up the sites that are due. Returns how many were checked, failed and how many incidents changed hands."""
    now = now or datetime.now(timezone.utc)
    sites = db.table("sites").select("id,tenant_id,hostname,domain_checked_at").eq("status", "active").execute().data
    due = [s for s in sites if (checked := _parse(s.get("domain_checked_at"))) is None or now - checked >= RECHECK_AFTER]
    due.sort(key=lambda s: s.get("domain_checked_at") or "")
    counts = {"checked": 0, "failed": 0}
    answers: dict[str, datetime | None] = {}  # one lookup per host name in a round

    for site in due[:limit]:
        host = site["hostname"]
        try:
            if host not in answers:
                answers[host] = lookup.expiry(host)
            expires = answers[host]
        except LookupFailed as exc:
            counts["failed"] += 1
            log.warning("domain lookup failed for site %s: %s", site["id"], exc)
            # Asked again in about an hour, not a day.
            retry_stamp = (now - RECHECK_AFTER + RETRY_AFTER_FAILURE).isoformat()
            db.table("sites").update({"domain_checked_at": retry_stamp}).eq("id", site["id"]).execute()
            continue
        db.table("sites").update(
            {"domain_expires_at": expires.isoformat() if expires else None, "domain_checked_at": now.isoformat()}
        ).eq("id", site["id"]).execute()
        counts["checked"] += 1
        if expires is not None:
            days = math.floor((expires - now).total_seconds() / 86400)
            apply_evaluation(db, UUID(site["tenant_id"]), UUID(site["id"]), evaluate_domain(days))
    return counts


async def domain_loop() -> None:
    """Runs for as long as the API runs. A failed round is logged and tried again later."""
    lookup = RdapLookup()
    while True:
        try:
            counts = await asyncio.to_thread(lambda: check_domains(get_supabase(), lookup))
            if counts["checked"] or counts["failed"]:
                log.info("domain expiry round: %s", counts)
        except Exception:
            log.exception("domain expiry round failed")
        await asyncio.sleep(ROUND_EVERY_SEC)
