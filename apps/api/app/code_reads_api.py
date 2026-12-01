"""The assistant reading the website's code: the request waits here, the collector answers it, the assistant gets the answer.

Read only. A request exists only when the owner switched "let the assistant read my code" on for the site (the tool checks), and the collector
only answers when ITS owner allowed it too (ALLOW_CODE_READ). The collector decides what may be read (inside the project folders only, never
.env files, keys or certificates; see collector/codeaccess.py) and hides secrets before the answer leaves the server; the API redacts again and
cuts the answer, because everything the collector sends is untrusted.

Nothing here can run a program or write a file: a request is a kind (list, read, search) with a relative path or a search text.
"""

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.db.client import get_supabase
from app.deps import CurrentSite, get_current_site
from app.redact import redact

log = logging.getLogger("watchdog.codereads")

router = APIRouter(prefix="/code-reads", tags=["code-reads"])

WAIT_SECONDS = 20.0
POLL_SECONDS = 0.5
REQUEST_LIFETIME = timedelta(seconds=60)
MAX_RESULT_CHARS = 14_000
MAX_LIST = 150
MAX_MATCHES = 25
PATH_OK = re.compile(r"^[A-Za-z0-9_./@+ -]{0,300}$")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")

_sleep = time.sleep  # a test replaces it


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_request(db: Any, tenant_id: UUID, site_id: UUID, action: str, path: str = "", query: str = "", project: str = "", start: int = 1) -> str:
    """Queue one read for the collector and return its id. The values were checked by the caller; they are only relative paths and plain text."""
    row = db.table("code_reads").insert({
        "tenant_id": str(tenant_id), "site_id": str(site_id), "action": action, "path": path, "query": query, "project": project, "start_line": start,
        "status": "pending", "created_at": _now().isoformat(),
    }).execute().data[0]
    return row["id"]


def wait_for_answer(db: Any, request_id: str, timeout: float | None = None) -> dict[str, Any] | None:
    """The collector's answer, or None when it did not come in time (the request is then left to expire)."""
    deadline = time.monotonic() + (WAIT_SECONDS if timeout is None else timeout)
    while True:
        rows = db.table("code_reads").select("status,result,error").eq("id", request_id).limit(1).execute().data
        if rows and rows[0]["status"] in ("done", "failed"):
            return {"status": rows[0]["status"], "result": rows[0].get("result"), "error": rows[0].get("error")}
        if time.monotonic() >= deadline:
            db.table("code_reads").update({"status": "expired"}).eq("id", request_id).in_("status", ["pending", "running"]).execute()
            return None
        _sleep(POLL_SECONDS)


def clean_answer(result: Any) -> dict[str, Any]:
    """What the collector sent, made safe to hand to the assistant: only the fields of a reply, redacted again, cut."""
    if not isinstance(result, dict):
        return {"ok": False, "error": "the answer could not be read"}
    if result.get("ok") is not True:
        return {"ok": False, "error": redact(str(result.get("error") or "that could not be read"))[:200]}
    out: dict[str, Any] = {"ok": True}
    if isinstance(result.get("text"), str):
        out["text"] = redact(result["text"])[:MAX_RESULT_CHARS]
        for key in ("lines", "from_line"):
            if isinstance(result.get(key), int) and not isinstance(result.get(key), bool):
                out[key] = result[key]
        out["more"] = result.get("more") is True
    if isinstance(result.get("entries"), list):
        out["entries"] = [redact(str(e))[:120] for e in result["entries"][:MAX_LIST]]
        out["truncated"] = result.get("truncated") is True
    if isinstance(result.get("matches"), list):
        out["matches"] = [redact(str(m))[:300] for m in result["matches"][:MAX_MATCHES]]
        out["truncated"] = result.get("truncated") is True
    return out


# ---- the collector's side

class ResultIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ok: bool
    error: str | None = Field(None, max_length=300)
    text: str | None = Field(None, max_length=40_000)
    lines: int | None = None
    from_line: int | None = None
    more: bool | None = None
    entries: list[str] | None = Field(None, max_length=500)
    matches: list[str] | None = Field(None, max_length=500)
    truncated: bool | None = None


@router.get("/next")
def next_request(site: CurrentSite = Depends(get_current_site)) -> dict[str, Any]:
    """The oldest read this site's collector has not answered yet, or {"request": null}. Polled every few seconds."""
    db = get_supabase()
    since = (_now() - REQUEST_LIFETIME).isoformat()
    rows = (
        db.table("code_reads").select("id,action,path,query,project,start_line,created_at")
        .eq("site_id", str(site.id)).eq("tenant_id", str(site.tenant_id)).eq("status", "pending").gte("created_at", since).order("created_at").limit(1).execute().data
    )
    if not rows:
        return {"request": None}
    row = rows[0]
    claimed = db.table("code_reads").update({"status": "running"}).eq("id", row["id"]).eq("status", "pending").execute().data
    if not claimed:
        return {"request": None}
    return {"request": {"id": row["id"], "action": row["action"], "path": row.get("path") or "", "query": row.get("query") or "", "project": row.get("project") or "", "start": row.get("start_line") or 1}}


@router.post("/{request_id}/result")
def report_result(request_id: UUID, body: ResultIn, site: CurrentSite = Depends(get_current_site)) -> dict[str, bool]:
    """The collector's answer. Only a request of THIS site that is waiting for one is accepted, and only once."""
    db = get_supabase()
    answer = body.model_dump(exclude_none=True)
    stored = db.table("code_reads").update(
        {"status": "done" if body.ok else "failed", "result": answer, "error": None if body.ok else (body.error or "failed"), "finished_at": _now().isoformat()}
    ).eq("id", str(request_id)).eq("site_id", str(site.id)).eq("tenant_id", str(site.tenant_id)).eq("status", "running").execute().data
    return {"accepted": bool(stored)}
