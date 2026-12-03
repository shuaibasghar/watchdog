"""Live reads: the assistant asks the server a named, read-only question; the request waits here, the collector answers it.

Read only. A request is a probe NAME (the collector has its own fixed list, collector/probes.py) and a few plain arguments that the tool
checked. The collector hides secrets before the answer leaves the server; the API cleans it again (every string redacted and cut, lists and
depth limited), because everything the collector sends is untrusted. Nothing here can run a program or write a file.

The collector says, each time it asks for work, which probes it knows. That is how an old collector (or one with WD_LIVE=0) is told apart
from a slow one at once, with the fix, instead of after a wait.
"""

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.db.client import get_supabase
from app.deps import CurrentSite, get_current_site
from app.redact import redact

log = logging.getLogger("watchdog.livereads")

router = APIRouter(prefix="/live-reads", tags=["live-reads"])

WAIT_SECONDS = 30.0
POLL_SECONDS = 0.4
REQUEST_LIFETIME = timedelta(seconds=60)
SEEN_FRESH = timedelta(minutes=3)  # a collector that asked for work this recently is listening
MARK_EVERY = timedelta(seconds=60)  # how often "seen" is written (not on every poll)
MAX_STRING = 2000
MAX_LIST = 500
MAX_DEPTH = 6
MAX_KEYS = 80
MAX_RESULT_CHARS = 60_000
PROBE_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
UPDATE_HINT = ("Update the collector on the server: run the install command from the dashboard again (Settings > Collector), "
               "or check that it is running: sudo systemctl status watchdog-collector")

_sleep = time.sleep  # a test replaces it
_last_mark: dict[str, datetime] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class NotListening(Exception):
    """The collector cannot answer this read now; the message says why and what to do."""


def check_listening(db: Any, tenant_id: UUID, site_id: UUID, probe: str, now: datetime | None = None) -> None:
    """Raise NotListening when the site's collector is not asking for live reads, or does not know this one."""
    rows = db.table("sites").select("live_seen_at,live_probes").eq("id", str(site_id)).eq("tenant_id", str(tenant_id)).limit(1).execute().data
    row = rows[0] if rows else {}
    seen = row.get("live_seen_at")
    now = now or _now()
    if not seen:
        raise NotListening("The collector on the server has never answered a live read: it is an older version, or live reads are off (WD_LIVE=0). " + UPDATE_HINT)
    try:
        seen_at = datetime.fromisoformat(str(seen).replace("Z", "+00:00"))
    except ValueError:
        seen_at = None
    if seen_at is None or now - seen_at > SEEN_FRESH:
        raise NotListening("The collector has not been in touch for a few minutes, so the server cannot be asked right now. " + UPDATE_HINT)
    known = row.get("live_probes")
    if isinstance(known, list) and known and probe not in known:
        raise NotListening(f"The collector on the server is older and cannot do this read ({probe}). " + UPDATE_HINT)


def create_request(db: Any, tenant_id: UUID, site_id: UUID, probe: str, args: dict[str, Any]) -> str:
    """Queue one read for the collector and return its id. The probe and the arguments were checked by the tool."""
    row = db.table("live_reads").insert({
        "tenant_id": str(tenant_id), "site_id": str(site_id), "probe": probe, "args": args, "status": "pending", "created_at": _now().isoformat(),
    }).execute().data[0]
    return row["id"]


def wait_for_answer(db: Any, request_id: str, timeout: float | None = None) -> dict[str, Any] | None:
    """The collector's answer, or None when it did not come in time (the request is then marked expired)."""
    deadline = time.monotonic() + (WAIT_SECONDS if timeout is None else timeout)
    while True:
        rows = db.table("live_reads").select("status,result,error").eq("id", request_id).limit(1).execute().data
        if rows and rows[0]["status"] in ("done", "failed"):
            return {"status": rows[0]["status"], "result": rows[0].get("result"), "error": rows[0].get("error")}
        if time.monotonic() >= deadline:
            db.table("live_reads").update({"status": "expired"}).eq("id", request_id).in_("status", ["pending", "running"]).execute()
            return None
        _sleep(POLL_SECONDS)


def clean_value(value: Any, depth: int = 0) -> Any:
    """Any JSON value from the collector, made safe: strings redacted and cut, lists, keys and depth limited."""
    if depth > MAX_DEPTH:
        return "...(cut)"
    if isinstance(value, str):
        return redact(value)[:MAX_STRING]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, list):
        return [clean_value(v, depth + 1) for v in value[:MAX_LIST]]
    if isinstance(value, dict):
        return {redact(str(k))[:80]: clean_value(v, depth + 1) for k, v in list(value.items())[:MAX_KEYS]}
    return redact(str(value))[:MAX_STRING]


def clean_answer(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"ok": False, "error": "the answer could not be read"}
    if result.get("ok") is not True:
        return {"ok": False, "error": redact(str(result.get("error") or "that could not be read"))[:300]}
    data = clean_value(result.get("data") if isinstance(result.get("data"), dict) else {})
    return {"ok": True, "data": data}


# ---- the collector's side

class ResultIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ok: bool
    error: str | None = Field(None, max_length=300)
    data: dict[str, Any] | None = None


def _mark_seen(db: Any, site: CurrentSite, known: list[str]) -> None:
    now = _now()
    key = f"{site.id}:{','.join(known)}"
    if (last := _last_mark.get(key)) and now - last < MARK_EVERY:
        return
    _last_mark[key] = now
    try:
        db.table("sites").update({"live_seen_at": now.isoformat(), "live_probes": known}).eq("id", str(site.id)).eq("tenant_id", str(site.tenant_id)).execute()
    except Exception:  # noqa: BLE001 - without the column (migration not run) the reads still work, the tool only waits longer
        log.warning("could not note that the collector is listening for live reads")


@router.get("/next")
def next_request(probes: str = Query("", max_length=2000), site: CurrentSite = Depends(get_current_site)) -> dict[str, Any]:
    """The oldest read this site's collector has not answered yet, or {"request": null}. Polled every couple of seconds."""
    db = get_supabase()
    known = sorted({p for p in probes.split(",") if PROBE_NAME.fullmatch(p)})[:100]
    _mark_seen(db, site, known)
    since = (_now() - REQUEST_LIFETIME).isoformat()
    rows = (
        db.table("live_reads").select("id,probe,args,created_at")
        .eq("site_id", str(site.id)).eq("tenant_id", str(site.tenant_id)).eq("status", "pending").gte("created_at", since).order("created_at").limit(1).execute().data
    )
    if not rows:
        return {"request": None}
    row = rows[0]
    claimed = db.table("live_reads").update({"status": "running"}).eq("id", row["id"]).eq("status", "pending").execute().data
    if not claimed:
        return {"request": None}
    return {"request": {"id": row["id"], "probe": row["probe"], "args": row.get("args") or {}}}


@router.post("/{request_id}/result")
def report_result(request_id: UUID, body: ResultIn, site: CurrentSite = Depends(get_current_site)) -> dict[str, bool]:
    """The collector's answer. Only a request of THIS site that is waiting for one is accepted, and only once."""
    db = get_supabase()
    answer: dict[str, Any] = {"ok": body.ok}
    if body.ok:
        answer["data"] = body.data or {}
        if len(str(answer["data"])) > MAX_RESULT_CHARS * 2:
            answer = {"ok": False, "error": "the answer was too long"}
    else:
        answer["error"] = body.error or "failed"
    stored = db.table("live_reads").update(
        {"status": "done" if answer["ok"] else "failed", "result": answer, "error": None if answer["ok"] else str(answer.get("error"))[:300], "finished_at": _now().isoformat()}
    ).eq("id", str(request_id)).eq("site_id", str(site.id)).eq("tenant_id", str(site.tenant_id)).eq("status", "running").execute().data
    return {"accepted": bool(stored)}
