"""What the dashboard's WhatsApp page needs: is it set up, who can be messaged right now, the recent messages, and a test message."""

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.whatsapp import store
from app.whatsapp.client import WhatsAppClient, clean_secret, digits
from app.whatsapp.webhook import get_client

log = logging.getLogger("watchdog.whatsapp")

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

MESSAGES_SHOWN = 30
TEST_TEXT = "WatchDog test: this message was sent as plain text, with no template. Ask me anything about your site."


def _people(db: Any, user: CurrentUser) -> list[dict[str, Any]]:
    """The numbers of the account (owners and contacts), confirmed or not, each with its window."""
    now = datetime.now(timezone.utc)
    found: list[dict[str, Any]] = []
    for member in db.table("tenant_members").select("user_id").eq("tenant_id", str(user.tenant_id)).execute().data:
        for p in db.table("profiles").select("user_id,full_name,phone,phone_verified_at").eq("user_id", member["user_id"]).execute().data:
            if p.get("phone"):
                found.append({"name": p["full_name"], "phone": p["phone"], "kind": "owner", "verified": bool(p.get("phone_verified_at")), "is_self": p["user_id"] == str(user.id)})
    for p in db.table("people").select("name,phone,verified_at").eq("tenant_id", str(user.tenant_id)).execute().data:
        found.append({"name": p["name"], "phone": p["phone"], "kind": "contact", "verified": bool(p.get("verified_at")), "is_self": False})
    for person in found:
        closes = store.window_closes_at(db, person["phone"], now)
        person["window_open"] = closes is not None
        person["window_closes_at"] = closes.isoformat() if closes else None
    return found


def _last_problem(messages: list[dict[str, Any]]) -> str | None:
    """The reason the newest message that WatchDog tried to send failed, when it did (a refused token shows here at once)."""
    for m in messages:  # newest first
        if m["direction"] == "out":
            status_text = m.get("status") or ""
            return status_text[len("failed: "):] if status_text.startswith("failed: ") else None
    return None


@router.get("/check")
def check_connection(user: CurrentUser = Depends(get_current_user), client: WhatsAppClient | None = Depends(get_client)) -> dict[str, Any]:
    """Test the access token and the phone number id with Meta, without sending a message."""
    if client is None:
        return {"ok": False, "problem": "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are not set on this server."}
    result = client.check()
    return {"ok": result.ok, "problem": None if result.ok else result.error}


@router.get("/status")
def whatsapp_status(user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    db = get_supabase()
    business = settings.whatsapp_business_number
    messages = db.table("wa_messages").select("id,direction,phone,body,message_type,status,created_at").eq("tenant_id", str(user.tenant_id)).order("created_at", desc=True).limit(MESSAGES_SHOWN).execute().data
    return {
        "can_send": bool(clean_secret(settings.whatsapp_access_token) and clean_secret(settings.whatsapp_phone_number_id)),
        "can_receive": bool(clean_secret(settings.whatsapp_app_secret) and clean_secret(settings.whatsapp_verify_token)),
        "last_problem": _last_problem(messages),
        "business_number": business or None,
        "chat_link": f"https://wa.me/{digits(business)}" if digits(business) else None,
        "people": _people(db, user),
        "messages": [{"id": m["id"], "direction": m["direction"], "phone": m["phone"], "text": m["body"], "type": m["message_type"], "status": m["status"], "at": m["created_at"]} for m in messages],
    }


MAX_HISTORY = 100


@router.get("/history")
def history(limit: int = 40, before: str | None = None, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    """The saved conversations of the account, newest first: every WhatsApp message (both ways) and every question asked in the
    dashboard chat with its answer. `before` (a time from an earlier page) asks for the older ones."""
    limit = max(1, min(limit, MAX_HISTORY))
    db = get_supabase()
    tenant = str(user.tenant_id)
    if before is not None:
        try:
            datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="before must be a time")

    wa = db.table("wa_messages").select("id,direction,phone,body,message_type,status,created_at").eq("tenant_id", tenant)
    runs = db.table("agent_runs").select("id,site_id,input,reply,outcome,started_at,finished_at").eq("tenant_id", tenant).eq("channel", "web")
    if before is not None:
        wa, runs = wa.lt("created_at", before), runs.lt("started_at", before)
    wa_rows = wa.order("created_at", desc=True).limit(limit).execute().data
    run_rows = runs.order("started_at", desc=True).limit(limit).execute().data
    sites = {s["id"]: s["name"] for s in db.table("sites").select("id,name").eq("tenant_id", tenant).execute().data}

    items: list[dict[str, Any]] = [
        {"id": f"wa-{m['id']}", "source": "whatsapp", "direction": m["direction"], "text": m["body"], "kind": m["message_type"], "status": m["status"], "phone": m["phone"], "at": m["created_at"]}
        for m in wa_rows
    ]
    for r in run_rows:
        site = sites.get(r["site_id"])
        items.append({"id": f"q-{r['id']}", "source": "dashboard", "direction": "in", "text": r["input"], "kind": "question", "status": None, "phone": None, "site": site, "at": r["started_at"]})
        if r.get("reply"):
            items.append({"id": f"a-{r['id']}", "source": "dashboard", "direction": "out", "text": r["reply"], "kind": "answer", "status": r.get("outcome"), "phone": None, "site": site, "at": r.get("finished_at") or r["started_at"]})
    # A source that returned a full page may have older rows it did not return, so nothing older than ITS oldest row is shown yet:
    # otherwise the next page could skip some of them.
    oldest = []
    if len(wa_rows) == limit:
        oldest.append(wa_rows[-1]["created_at"])
    if len(run_rows) == limit:
        oldest.append(run_rows[-1]["started_at"])
    floor = max(oldest) if oldest else None
    items = [i for i in items if floor is None or i["at"] >= floor]
    items.sort(key=lambda i: (i["at"], i["id"]), reverse=True)
    page = items[:limit]
    more = floor is not None or len(items) > limit
    return {"items": page, "next_before": page[-1]["at"] if page and more else None}


@router.post("/test")
def send_test(user: CurrentUser = Depends(get_current_user), client: WhatsAppClient | None = Depends(get_client)) -> dict[str, Any]:
    """Send a test message to the logged in owner's own confirmed number, if their window is open."""
    if client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="WhatsApp sending is not set up on this server.")
    db = get_supabase()
    mine = next((p for p in _people(db, user) if p["is_self"]), None)
    if mine is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You have no WhatsApp number on your account.")
    if not mine["verified"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Your number is not confirmed yet. Send VERIFY to the WatchDog number from WhatsApp.")
    if not mine["window_open"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The 24 hour window is closed. Send any message to the WatchDog number from WhatsApp first, then try again.")
    result = client.send_text(mine["phone"], TEST_TEXT)
    store.record(db, wa_message_id=result.wa_message_id, tenant_id=user.tenant_id, phone=mine["phone"], direction="out", body=TEST_TEXT, message_type="text",
                 status="sent" if result.ok else f"failed: {result.error}")
    if not result.ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=result.error or "WhatsApp could not send it.")
    return {"sent": True}
