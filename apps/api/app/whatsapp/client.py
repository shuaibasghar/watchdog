"""Sending WhatsApp messages through Meta's Cloud API: plain text and buttons, never a template.

A message that is not a template can only be sent while the 24 hour window is open, that is within 24 hours of the last
message the PERSON sent to the business number. Outside the window Meta refuses it (error 131047). This client does not try to
get around that: it reports `window_closed`, and the caller decides what to do (show it, try again later). Nothing here sends
a template message, so nothing here costs a template fee.
"""

import logging
import re
from dataclasses import dataclass

import httpx

from app.redact import redact

log = logging.getLogger("watchdog.whatsapp")

GRAPH_URL = "https://graph.facebook.com"
MAX_TEXT = 4000  # Meta allows 4096
MAX_BUTTON_BODY = 1000  # Meta allows 1024
MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
WINDOW_CLOSED_CODES = {131047, 131051}  # "re-engagement message": the 24 hour window is closed
TIMEOUT_S = 10.0


class NotConfigured(Exception):
    """The access token or the phone number id is missing."""


@dataclass(frozen=True)
class SendResult:
    ok: bool
    wa_message_id: str | None = None
    error: str | None = None
    window_closed: bool = False


def digits(phone: str) -> str:
    """Meta wants the number without the plus sign."""
    return re.sub(r"\D", "", phone or "")


class WhatsAppClient:
    def __init__(self, *, token: str, phone_number_id: str, version: str = "v21.0", http: httpx.Client | None = None):
        if not token or not phone_number_id:
            raise NotConfigured("WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are not set")
        self._url = f"{GRAPH_URL}/{version}/{phone_number_id}/messages"
        self._token = token
        self._http = http or httpx.Client(timeout=TIMEOUT_S)

    def _post(self, payload: dict) -> SendResult:
        try:
            response = self._http.post(self._url, json={"messaging_product": "whatsapp", **payload}, headers={"Authorization": f"Bearer {self._token}"})
        except httpx.HTTPError as exc:
            log.warning("whatsapp send failed: %s", type(exc).__name__)
            return SendResult(False, error="Meta could not be reached.")
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200:
            messages = body.get("messages") if isinstance(body, dict) else None
            wa_id = messages[0].get("id") if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
            return SendResult(True, wa_message_id=wa_id)
        error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        code = error.get("code")
        closed = code in WINDOW_CLOSED_CODES
        # The token is never part of what is logged or returned.
        log.warning("whatsapp refused a message: http=%s code=%s", response.status_code, code)
        if closed:
            return SendResult(False, error="The 24 hour window is closed: the person has to message the WatchDog number first.", window_closed=True)
        return SendResult(False, error=redact(str(error.get("message") or f"Meta answered {response.status_code}"))[:200])

    def send_text(self, to: str, body: str) -> SendResult:
        return self._post({"to": digits(to), "type": "text", "text": {"body": body[:MAX_TEXT], "preview_url": False}})

    def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]]) -> SendResult:
        """A message with up to three reply buttons: (id, title) each. The id comes back when the person presses one."""
        chosen = [{"type": "reply", "reply": {"id": bid[:256], "title": title[:MAX_BUTTON_TITLE]}} for bid, title in buttons[:MAX_BUTTONS]]
        return self._post({
            "to": digits(to), "type": "interactive",
            "interactive": {"type": "button", "body": {"text": body[:MAX_BUTTON_BODY]}, "action": {"buttons": chosen}},
        })


def client_from_settings(settings) -> WhatsAppClient | None:
    """The client for this server's settings, or None when WhatsApp is not set up."""
    try:
        return WhatsAppClient(token=settings.whatsapp_access_token, phone_number_id=settings.whatsapp_phone_number_id, version=settings.whatsapp_api_version)
    except NotConfigured:
        return None
