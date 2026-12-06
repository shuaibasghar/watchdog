"""Finds collectors that stopped reporting.

A quiet collector means we cannot see the site at all, so the site is "unknown", never "down".
This is the only rule that must run on a timer: the other rules run when a sample arrives, and a
silent collector sends nothing.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from postgrest.exceptions import APIError

from app.db.client import get_supabase
from app.deps import is_paused
from app.rules.store import UNIQUE_VIOLATION
from app.rules.thresholds import DEFAULT_THRESHOLDS

log = logging.getLogger("watchdog.rules")

CHECK_EVERY_SEC = 30


def check_silent_collectors(
    db: Any,
    now: datetime | None = None,
    silent_after_sec: int = DEFAULT_THRESHOLDS.silent_after_sec,
) -> int:
    """Open a `collector_offline` incident for every active site whose collector went quiet.

    Returns how many incidents were opened. Uses `updated_at`, which is set by our own clock on
    every sample, so a collector with a wrong clock cannot hide.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(seconds=silent_after_sec)).isoformat()

    quiet = db.table("site_status").select("site_id,tenant_id").lt("updated_at", cutoff).execute().data
    if not quiet:
        return 0
    site_ids = [row["site_id"] for row in quiet]

    # A site that was suspended or is not verified is not expected to report, and neither is one whose collector the
    # owner paused (to save database space).
    active = {
        r["id"]
        for r in db.table("sites").select("id,settings").in_("id", site_ids).eq("status", "active").execute().data
        if not is_paused(r.get("settings"))
    }
    already = {
        r["site_id"]
        for r in db.table("incidents")
        .select("site_id")
        .eq("type", "collector_offline")
        .neq("status", "resolved")
        .in_("site_id", site_ids)
        .execute()
        .data
    }

    opened = 0
    for row in quiet:
        if row["site_id"] not in active or row["site_id"] in already:
            continue
        try:
            db.table("incidents").insert(
                {
                    "tenant_id": row["tenant_id"],
                    "site_id": row["site_id"],
                    "type": "collector_offline",
                    "severity": "warning",
                    "title": "The collector stopped reporting, so the site status is unknown",
                    "evidence": {"silent_for_at_least_sec": silent_after_sec},
                }
            ).execute()
            opened += 1
            log.info("incident opened: site=%s type=collector_offline", row["site_id"])
        except APIError as exc:
            if exc.code != UNIQUE_VIOLATION:
                raise
    return opened


async def silence_loop() -> None:
    """Runs for as long as the API runs. A failed round is logged and tried again later."""
    while True:
        try:
            await asyncio.to_thread(lambda: check_silent_collectors(get_supabase()))
        except Exception:
            log.exception("silent collector check failed")
        await asyncio.sleep(CHECK_EVERY_SEC)
