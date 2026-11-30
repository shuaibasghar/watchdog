"""The look from outside, on a timer: is each verified site reachable from the internet, as a visitor would see it?

The collector sits on the server, so it cannot see a broken DNS record, a certificate that only fails for visitors, or a firewall
in between (see the "Scan all" button, which does the same look when a person presses it). This does it by itself every few
minutes, and opens an `unreachable_outside` incident (which sends the usual WhatsApp alert) when a site cannot be reached, and
closes it when the site answers again.

Careful about false alarms: one failed look is not enough. A site must fail on two looks in a row before an incident opens, and a
single good look closes it. A look that this server was not allowed to make (`unknown`) changes nothing either way.

Only the host name of a site an account has verified is ever requested, through the same guard as the button (public addresses
only), so this cannot be pointed at anything else. It never changes a site and never touches its data.
"""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from uuid import UUID

from app.alert_settings import thresholds_for
from app.config import get_settings
from app.db.client import get_supabase
from app.net_guard import Probe
from app.rules.engine import Evaluation, Finding
from app.rules.store import apply_evaluation
from app.scan_api import scan_one

log = logging.getLogger("watchdog.external")

INCIDENT_TYPE = "unreachable_outside"
LOOKS_IN_A_ROW = 2
MAX_SITES_PER_ROUND = 200
MAX_PARALLEL = 5
FIRST_ROUND_AFTER_SEC = 45

REASONS = {
    "dns": "its name does not resolve",
    "refused": "the connection was refused",
    "timeout": "it did not answer in time",
    "deadline": "it did not answer in time",
    "tls": "its certificate does not work",
    "redirects": "it redirects in a loop",
}

# Failed looks in a row, per site. In memory: a restart of the API starts the count again, which only delays an alert by a round.
_failed_in_a_row: dict[str, int] = {}


def reason_for(result: dict[str, Any]) -> str:
    if result.get("http_status") and result["http_status"] >= 500:
        return f"it answers with an error ({result['http_status']})"
    return REASONS.get(result.get("error_kind") or "", "it does not answer")


def evaluate_outside(result: dict[str, Any], failed_in_a_row: int) -> Evaluation:
    """What one look means: a problem after enough failures in a row, a recovery after one good look, nothing when it could not look."""
    out = Evaluation()
    status = result["status"]
    if status == "down":
        if failed_in_a_row >= LOOKS_IN_A_ROW:
            out.firing[INCIDENT_TYPE] = Finding(
                type=INCIDENT_TYPE,
                severity="critical",
                title=f"The site cannot be reached from the internet: {reason_for(result)}",
                evidence={
                    "checked_from": "api", "error_kind": result.get("error_kind"), "http_status": result.get("http_status"),
                    "scheme": result.get("scheme"), "failed_looks_in_a_row": failed_in_a_row,
                },
            )
    elif status in ("up", "degraded"):
        out.clear.add(INCIDENT_TYPE)
    return out


def check_outside(
    db: Any, probe_fn: Callable[..., Probe] | None = None, now: datetime | None = None, limit: int = MAX_SITES_PER_ROUND,
) -> dict[str, int]:
    """One round over the verified sites. Returns how many were looked at and how many looked down."""
    sites = db.table("sites").select("id,tenant_id,name,hostname").eq("status", "active").execute().data
    sites = sorted(sites, key=lambda s: s["id"])[:limit]
    slow: dict[str, int] = {}

    def slow_ms(tenant_id: str) -> int:
        if tenant_id not in slow:
            slow[tenant_id] = thresholds_for(db, UUID(tenant_id)).slow_ms
        return slow[tenant_id]

    limits = {s["id"]: slow_ms(s["tenant_id"]) for s in sites}
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        results = list(pool.map(lambda s: scan_one(s, limits[s["id"]], probe_fn, now), sites))

    for stale in set(_failed_in_a_row) - {s["id"] for s in sites}:
        del _failed_in_a_row[stale]
    down = 0
    for site, result in zip(sites, results):
        if result["status"] == "down":
            _failed_in_a_row[site["id"]] = _failed_in_a_row.get(site["id"], 0) + 1
            down += 1
        elif result["status"] in ("up", "degraded"):
            _failed_in_a_row[site["id"]] = 0
        apply_evaluation(db, UUID(site["tenant_id"]), UUID(site["id"]), evaluate_outside(result, _failed_in_a_row.get(site["id"], 0)))
    return {"looked": len(sites), "down": down}


async def external_loop() -> None:
    """Runs for as long as the API runs. A failed round is logged and the next one still happens."""
    every = get_settings().external_check_interval_sec
    if every <= 0:
        log.info("outside checks are switched off (EXTERNAL_CHECK_INTERVAL_SEC=0)")
        return
    await asyncio.sleep(FIRST_ROUND_AFTER_SEC)
    while True:
        try:
            counts = await asyncio.to_thread(lambda: check_outside(get_supabase()))
            if counts["down"]:
                log.info("outside check round: %s", counts)
        except Exception:
            log.exception("outside check round failed")
        await asyncio.sleep(every)
