"""POST /sites/{id}/scan and POST /sites/scan: look at a site right now, from outside, as a visitor would.

This is the "Scan now" button. The collector looks from inside the server every 30 seconds; this looks from the WatchDog
server, over the internet, so it also catches what the collector cannot see (a name that no longer resolves, a certificate
that does not work, a firewall in between). It never touches the site's own data and never opens an incident.

It makes outbound requests on a person's behalf, so it is held tight:
- only the HOST NAME of a site the account has verified is ever requested (nothing the caller types), through the SSRF
  guard (public addresses only, the checked address is the one connected to);
- a site can be scanned once every 10 seconds, and an account 30 times an hour. These counters live in this process: with
  several API processes each has its own, which is acceptable for this limit and is said here so nobody believes more.
"""

import asyncio
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.net_guard import Probe, probe
from app.alert_settings import thresholds_for

router = APIRouter(prefix="/sites", tags=["scan"])

SITE_MIN_INTERVAL_S = 10.0
TENANT_MAX_PER_HOUR = 30
HOUR_S = 3600.0
MAX_PARALLEL = 5


class ScanLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._site_last: dict[str, float] = {}
        self._tenant: dict[str, deque[float]] = defaultdict(deque)

    def check(self, tenant_id: str, site_ids: list[str]) -> int:
        """Seconds to wait before this may run, or 0 when it may (and then it is counted)."""
        now = self._clock()
        recent = self._tenant[tenant_id]
        while recent and now - recent[0] >= HOUR_S:
            recent.popleft()
        wait = 0.0
        for sid in site_ids:
            last = self._site_last.get(sid)
            if last is not None and now - last < SITE_MIN_INTERVAL_S:
                wait = max(wait, SITE_MIN_INTERVAL_S - (now - last))
        if len(recent) + len(site_ids) > TENANT_MAX_PER_HOUR:
            wait = max(wait, HOUR_S - (now - recent[0])) if recent else HOUR_S
        if wait > 0:
            return max(1, int(wait) + 1)
        for sid in site_ids:
            self._site_last[sid] = now
            recent.append(now)
        return 0


limiter = ScanLimiter()


def look(hostname: str, probe_fn: Callable[..., Probe] | None = None) -> tuple[Probe, str]:
    """Try https; a site with no working certificate or nothing on 443 is tried on plain http too. Returns (probe, scheme)."""
    probe_fn = probe_fn or probe  # looked up now, so a test can replace `probe`
    first = probe_fn(f"https://{hostname}/")
    if first.error_kind in ("refused", "tls"):
        second = probe_fn(f"http://{hostname}/", allow_http=True)
        if second.status is not None:
            return second, "http"
    return first, "https"


def verdict(result: Probe, slow_ms: int) -> str:
    """up, degraded (it answers, slowly), down, or unknown (this server was not allowed to look)."""
    if result.error_kind == "blocked":
        return "unknown"
    if result.status is None or result.status >= 500:
        return "down"
    return "degraded" if (result.elapsed_ms or 0) >= slow_ms else "up"


def scan_one(site: dict[str, Any], slow_ms: int, probe_fn: Callable[..., Probe] | None = None, now: datetime | None = None) -> dict[str, Any]:
    result, scheme = look(site["hostname"], probe_fn)
    return {
        "site_id": site["id"],
        "site_name": site["name"],
        "status": verdict(result, slow_ms),
        "http_status": result.status,
        "response_ms": result.elapsed_ms,
        "error_kind": result.error_kind,
        "scheme": scheme,
        "checked_from": "api",
        "checked_at": (now or datetime.now(timezone.utc)).isoformat(),
    }


def _active_sites(db: Any, user: CurrentUser, only: UUID | None = None) -> list[dict[str, Any]]:
    query = db.table("sites").select("id,name,hostname,status").eq("tenant_id", str(user.tenant_id))
    if only is not None:
        query = query.eq("id", str(only))
    return query.execute().data


def _refuse_if_limited(user: CurrentUser, site_ids: list[str]) -> None:
    wait = limiter.check(str(user.tenant_id), site_ids)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Scanning is limited. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )


@router.post("/scan")
async def scan_all(user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    """Scan every verified site of the account."""
    sites = [s for s in _active_sites(get_supabase(), user) if s["status"] == "active"]
    if not sites:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="There is no verified site to scan yet.")
    _refuse_if_limited(user, [s["id"] for s in sites])
    slow_ms = thresholds_for(get_supabase(), user.tenant_id).slow_ms
    gate = asyncio.Semaphore(MAX_PARALLEL)

    async def one(site: dict[str, Any]) -> dict[str, Any]:
        async with gate:
            return await asyncio.to_thread(scan_one, site, slow_ms)

    return {"results": list(await asyncio.gather(*(one(s) for s in sites)))}


@router.post("/{site_id}/scan")
async def scan_site(site_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    """Scan one site of the account."""
    rows = _active_sites(get_supabase(), user, site_id)
    if not rows:
        # Another account's site and one that does not exist look the same.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="site not found")
    site = rows[0]
    if site["status"] != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verify the domain before scanning it.")
    _refuse_if_limited(user, [site["id"]])
    return await asyncio.to_thread(scan_one, site, thresholds_for(get_supabase(), user.tenant_id).slow_ms)
