"""What the dashboard's WhatsApp page needs: is it set up, who can be messaged right now, the recent messages, and a test message."""

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.whatsapp import store
from app.whatsapp.client import WhatsAppClient, digits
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


@router.get("/status")
def whatsapp_status(user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    db = get_supabase()
    business = settings.whatsapp_business_number
    messages = db.table("wa_messages").select("id,direction,phone,body,message_type,status,created_at").eq("tenant_id", str(user.tenant_id)).order("created_at", desc=True).limit(MESSAGES_SHOWN).execute().data
    return {
        "can_send": bool(settings.whatsapp_access_token and settings.whatsapp_phone_number_id),
        "can_receive": bool(settings.whatsapp_app_secret and settings.whatsapp_verify_token),
        "business_number": business or None,
        "chat_link": f"https://wa.me/{digits(business)}" if digits(business) else None,
        "people": _people(db, user),
        "messages": [{"id": m["id"], "direction": m["direction"], "phone": m["phone"], "text": m["body"], "type": m["message_type"], "status": m["status"], "at": m["created_at"]} for m in messages],
    }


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
