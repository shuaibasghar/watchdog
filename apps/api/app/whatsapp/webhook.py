"""The webhook Meta calls: GET to verify the address once, POST for every incoming message and delivery report.

Every POST must carry a valid X-Hub-Signature-256 (HMAC-SHA256 of the raw body with the app secret), or it is refused: without
that anybody could post a made-up message "from" an owner and approve an action. With no app secret set, nothing is accepted.
The answer is sent at once and the work is done afterwards, because Meta gives up (and sends again) when the answer is slow.
"""

import hashlib
import hmac
import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import PlainTextResponse

from app.agent.llm import AgentLLM
from app.agent_api import get_llm
from app.config import get_settings
from app.db.client import get_supabase
from app.whatsapp.chat import Inbound, handle_inbound
from app.whatsapp.client import WhatsAppClient, clean_secret, client_from_settings

log = logging.getLogger("watchdog.whatsapp")

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

MAX_BODY_BYTES = 1_000_000


def get_client() -> WhatsAppClient | None:
    """A dependency, so tests can replace the sender."""
    return client_from_settings(get_settings())


def signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):])


def parse(payload: Any, phone_number_id: str) -> tuple[list[Inbound], list[dict[str, Any]]]:
    """The messages and the delivery reports in a webhook body, only those for OUR number. Anything odd is skipped."""
    inbound: list[Inbound] = []
    reports: list[dict[str, Any]] = []
    entries = payload.get("entry") if isinstance(payload, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        for change in (entry.get("changes") if isinstance(entry, dict) and isinstance(entry.get("changes"), list) else []):
            value = change.get("value") if isinstance(change, dict) else None
            if not isinstance(value, dict) or (value.get("metadata") or {}).get("phone_number_id") != phone_number_id:
                continue
            for message in value.get("messages") or []:
                if not isinstance(message, dict) or not message.get("id") or not str(message.get("from") or "").isdigit():
                    continue
                phone, kind = "+" + message["from"], message.get("type")
                if kind == "text" and isinstance(message.get("text"), dict):
                    inbound.append(Inbound(message["id"], phone, "text", str(message["text"].get("body") or "")))
                elif kind == "interactive" and isinstance(message.get("interactive"), dict):
                    reply = message["interactive"].get("button_reply") or message["interactive"].get("list_reply") or {}
                    inbound.append(Inbound(message["id"], phone, "button", str(reply.get("title") or ""), str(reply.get("id") or "") or None))
                else:
                    inbound.append(Inbound(message["id"], phone, "other"))
            for report in value.get("statuses") or []:
                if isinstance(report, dict) and report.get("id"):
                    reports.append(report)
    return inbound, reports


def _apply_reports(db: Any, reports: list[dict[str, Any]]) -> None:
    for report in reports:
        errors = report.get("errors")
        failure = errors[0].get("title") if isinstance(errors, list) and errors and isinstance(errors[0], dict) else None
        text = f"failed: {failure}" if report.get("status") == "failed" else str(report.get("status") or "")[:40]
        if text:
            db.table("wa_messages").update({"status": text[:200]}).eq("wa_message_id", str(report["id"])).eq("direction", "out").execute()


@router.get("/webhook")
def verify(request: Request) -> PlainTextResponse:
    """Meta calls this once when the webhook address is saved. The verify token is the secret that proves it is ours."""
    query = request.query_params
    expected = clean_secret(get_settings().whatsapp_verify_token)
    token, challenge = query.get("hub.verify_token", ""), query.get("hub.challenge")
    if expected and query.get("hub.mode") == "subscribe" and challenge is not None and hmac.compare_digest(token, expected):
        return PlainTextResponse(challenge)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="verification failed")


@router.post("/webhook")
async def receive(request: Request, background: BackgroundTasks, client: WhatsAppClient | None = Depends(get_client)) -> dict[str, bool]:
    settings = get_settings()
    secret = clean_secret(settings.whatsapp_app_secret)
    if not secret or client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="WhatsApp is not set up on this server.")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="too large")
    if not signature_ok(secret, raw, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="bad signature")
    try:
        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="not JSON")
    inbound, reports = parse(payload, clean_secret(settings.whatsapp_phone_number_id))
    db = get_supabase()
    provider: Callable[[], AgentLLM] = request.app.dependency_overrides.get(get_llm, get_llm)
    for message in inbound:
        background.add_task(handle_inbound, db, client, provider, message)
    if reports:
        background.add_task(_apply_reports, db, reports)
    return {"ok": True}
