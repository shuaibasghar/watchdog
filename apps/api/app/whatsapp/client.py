"""Sending WhatsApp messages through Meta's Cloud API: plain text and buttons, never a template.

A message that is not a template can only be sent while the 24 hour window is open, that is within 24 hours of the last
message the PERSON sent to the business number. Outside the window Meta refuses it (error 131047). This client does not try to
get around that: it reports `window_closed`, and the caller decides what to do (show it, try again later). Nothing here sends
a template message, so nothing here costs a template fee.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.redact import redact

log = logging.getLogger("watchdog.whatsapp")

GRAPH_URL = "https://graph.facebook.com"
MAX_TEXT = 4000  # Meta allows 4096
MAX_BUTTON_BODY = 1000  # Meta allows 1024
MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
WINDOW_CLOSED_CODES = {131047, 131051}  # "re-engagement message": the 24 hour window is closed
# Meta's "the token is not good" family: invalid or expired access token (190), expired session (102), missing permission (10, 200 to 299),
# access denied (131005). HTTP 401 means the same.
AUTH_CODES = {190, 102, 10, 131005}
NOT_ALLOWED_CODES = {131030}  # a test number can only write to the numbers on the recipient list in Meta's dashboard
AUTH_HELP = (
    "WhatsApp refused the access token (it is wrong, expired or has no permission). "
    "In Meta create a permanent token (Business settings > System users > Generate token, with whatsapp_business_messaging and "
    "whatsapp_business_management), put it in WHATSAPP_ACCESS_TOKEN without spaces or quotes, and restart the API."
)
NOT_ALLOWED_HELP = "WhatsApp will not send to this number yet: add it to the recipient list of the test number in Meta (WhatsApp > API Setup), or go live."


def clean_secret(value: str | None) -> str:
    """A value from the .env as it was meant: no spaces, line ends or quotes around it (a very common reason for a rejected token)."""
    return (value or "").strip().strip("\"'").strip()
TIMEOUT_S = 10.0


class NotConfigured(Exception):
    """The access token or the phone number id is missing."""


@dataclass(frozen=True)
class SendResult:
    ok: bool
    wa_message_id: str | None = None
    error: str | None = None
    window_closed: bool = False
    auth_error: bool = False  # the access token was refused: nothing can be sent until it is fixed


def digits(phone: str) -> str:
    """Meta wants the number without the plus sign."""
    return re.sub(r"\D", "", phone or "")


class WhatsAppClient:
    def __init__(self, *, token: str, phone_number_id: str, version: str = "v21.0", http: httpx.Client | None = None):
        token, phone_number_id = clean_secret(token), clean_secret(phone_number_id)
        if not token or not phone_number_id:
            raise NotConfigured("WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are not set")
        self._base = f"{GRAPH_URL}/{version}/{phone_number_id}"
        self._url = f"{self._base}/messages"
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
        if is_auth_failure(response.status_code, code):
            log.error("WhatsApp rejected the access token (http=%s code=%s). Fix WHATSAPP_ACCESS_TOKEN: %s", response.status_code, code, AUTH_HELP)
            return SendResult(False, error=AUTH_HELP, auth_error=True)
        if code in NOT_ALLOWED_CODES:
            return SendResult(False, error=NOT_ALLOWED_HELP)
        return SendResult(False, error=redact(str(error.get("message") or f"Meta answered {response.status_code}"))[:200])

    def check(self) -> SendResult:
        """Ask Meta about our own number with the token, to find out whether the token and the number id are good. Sends nothing."""
        try:
            response = self._http.get(self._base, params={"fields": "display_phone_number,verified_name"}, headers={"Authorization": f"Bearer {self._token}"})
        except httpx.HTTPError:
            return SendResult(False, error="Meta could not be reached.")
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200:
            return SendResult(True)
        error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        if is_auth_failure(response.status_code, error.get("code")):
            return SendResult(False, error=AUTH_HELP, auth_error=True)
        if error.get("code") == 100 or response.status_code == 404:
            return SendResult(False, error="Meta does not know this phone number id: check WHATSAPP_PHONE_NUMBER_ID (it is the id, not the phone number).")
        return SendResult(False, error=redact(str(error.get("message") or f"Meta answered {response.status_code}"))[:200])

    def send_text(self, to: str, body: str, reply_to: str | None = None) -> SendResult:
        """Plain text. With `reply_to` (the id of a message the person sent) it shows as a reply to that message, quoted above."""
        return self._post({"to": digits(to), "type": "text", "text": {"body": body[:MAX_TEXT], "preview_url": False}, **_context(reply_to)})

    def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]], reply_to: str | None = None) -> SendResult:
        """A message with up to three reply buttons: (id, title) each. The id comes back when the person presses one."""
        chosen = [{"type": "reply", "reply": {"id": bid[:256], "title": title[:MAX_BUTTON_TITLE]}} for bid, title in buttons[:MAX_BUTTONS]]
        return self._post({
            "to": digits(to), "type": "interactive",
            "interactive": {"type": "button", "body": {"text": body[:MAX_BUTTON_BODY]}, "action": {"buttons": chosen}}, **_context(reply_to),
        })


def _context(reply_to: str | None) -> dict[str, Any]:
    """Meta's way to answer a specific message: the id of that message (only ids Meta gave us, never text from a person)."""
    return {"context": {"message_id": reply_to}} if reply_to and re.fullmatch(r"wamid\.[A-Za-z0-9+/=_.-]{4,300}", reply_to) else {}


def is_auth_failure(http_status: int, code: Any) -> bool:
    return http_status == 401 or code in AUTH_CODES or (isinstance(code, int) and 200 <= code <= 299)


def client_from_settings(settings) -> WhatsAppClient | None:
    """The client for this server's settings, or None when WhatsApp is not set up."""
    try:
        return WhatsAppClient(token=settings.whatsapp_access_token, phone_number_id=settings.whatsapp_phone_number_id, version=settings.whatsapp_api_version)
    except NotConfigured:
        return None
