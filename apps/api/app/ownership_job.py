"""Keeps checking that the owner of a verified site still controls its domain.

Verification proves control once. A domain can change hands, or a record can be removed on purpose, so the DNS TXT record
is looked up again every few hours. A record that is missing a few checks in a row (a short DNS outage must not suspend
anybody) suspends the site: its collector token stops working, requests that were waiting are expired, and the owner can
verify again, which issues a new token. A lookup that itself fails changes nothing.

Only sites verified by DNS are checked; ones an admin verified (the demo seed) have no challenge to look up.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app import audit
from app import commands_core as core
from app.db.client import get_supabase
from app.dns_verify import DnsResult, check_txt

log = logging.getLogger("watchdog.ownership")

RECHECK_AFTER = timedelta(hours=6)
RETRY_AFTER_ERROR = timedelta(hours=1)
SUSPEND_AFTER_MISSING = 4  # checks in a row, so about 18 hours at the shortest
MAX_CHECKS_PER_ROUND = 50
ROUND_EVERY_SEC = 3600

Checker = Any  # (hostname, token) -> DnsResult


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _verified_token(db: Any, site_id: str) -> str | None:
    rows = db.table("domain_verifications").select("token,verified_at").eq("site_id", site_id).execute().data
    proven = sorted((r for r in rows if r.get("verified_at")), key=lambda r: r["verified_at"], reverse=True)
    return proven[0]["token"] if proven else None


def suspend(db: Any, site: dict[str, Any], now: datetime, missing: int) -> bool:
    """Suspend the site. False if it was no longer active (another round or an owner got there first)."""
    done = (
        db.table("sites")
        # No token works for a suspended site; the next verification issues a new one.
        .update({"status": "suspended", "collector_token_hash": None, "txt_missing_checks": missing, "txt_checked_at": now.isoformat()})
        .eq("id", site["id"])
        .eq("status", "active")
        .execute()
        .data
    )
    if not done:
        return False
    waiting = db.table("commands").select("*").eq("site_id", site["id"]).in_("status", ["pending", "approved"]).execute().data
    for command in waiting:
        core._expire(db, command, now, "the site was suspended")
    audit.write(
        db, site["tenant_id"], site["id"], "site_suspended", audit.SYSTEM,
        details={"site": site["hostname"], "reason": "The DNS TXT record that proves ownership is gone.", "missing_checks": missing},
    )
    log.warning("site %s suspended: the ownership record has been missing for %d checks", site["id"], missing)
    return True


def recheck_ownership(db: Any, now: datetime | None = None, checker: Checker = check_txt, limit: int = MAX_CHECKS_PER_ROUND) -> dict[str, int]:
    now = now or datetime.now(timezone.utc)
    sites = (
        db.table("sites")
        .select("id,tenant_id,hostname,txt_checked_at,txt_missing_checks")
        .eq("status", "active")
        .eq("verification_method", "dns_txt")
        .execute()
        .data
    )
    due = [s for s in sites if (last := _parse(s.get("txt_checked_at"))) is None or now - last >= RECHECK_AFTER]
    due.sort(key=lambda s: s.get("txt_checked_at") or "")
    counts = {"present": 0, "missing": 0, "errors": 0, "suspended": 0}

    for site in due[:limit]:
        token = _verified_token(db, site["id"])
        if token is None:
            continue  # nothing to look for
        result = checker(site["hostname"], token)
        if result is DnsResult.ERROR:
            counts["errors"] += 1
            # The lookup itself failed: no verdict either way, asked again in about an hour.
            retry = (now - RECHECK_AFTER + RETRY_AFTER_ERROR).isoformat()
            db.table("sites").update({"txt_checked_at": retry}).eq("id", site["id"]).execute()
        elif result is DnsResult.VERIFIED:
            counts["present"] += 1
            db.table("sites").update({"txt_missing_checks": 0, "txt_checked_at": now.isoformat()}).eq("id", site["id"]).execute()
        else:
            counts["missing"] += 1
            missing = int(site.get("txt_missing_checks") or 0) + 1
            if missing >= SUSPEND_AFTER_MISSING and suspend(db, site, now, missing):
                counts["suspended"] += 1
            elif missing < SUSPEND_AFTER_MISSING:
                db.table("sites").update({"txt_missing_checks": missing, "txt_checked_at": now.isoformat()}).eq("id", site["id"]).execute()
    return counts


async def ownership_loop() -> None:
    """Runs for as long as the API runs. A failed round is logged and tried again later."""
    while True:
        try:
            counts = await asyncio.to_thread(lambda: recheck_ownership(get_supabase()))
            if counts["missing"] or counts["errors"] or counts["suspended"]:
                log.info("ownership re-check: %s", counts)
        except Exception:
            log.exception("ownership re-check failed")
        await asyncio.sleep(ROUND_EVERY_SEC)
