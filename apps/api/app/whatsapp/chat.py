"""One incoming WhatsApp message: who wrote, what they want, and the answer sent back.

The same things as the web chat, through the same code: the owner commands (status, pending, approve CODE, reject CODE) are
handled in plain code first (`owner_commands`, with the approval checked again by `commands_core.decide`), and everything else
is a question for the agent, in the owner's own words, with the last few turns of the conversation as context. An Approve or
Reject BUTTON is nothing more than the typed command with its code.

Every reply here is plain text or buttons sent inside the 24 hour window the owner's message just opened: no template.
"""

import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app import owner_commands
from app.agent.limits import check_quota
from app.agent.llm import AgentLLM
from app.agent.recorder import RunRecorder
from app.agent.graph import run_agent
from app.config import get_settings
from app.deps import CurrentUser
from app.tools.base import ToolContext
from app.whatsapp import identity, store
from app.whatsapp.client import WhatsAppClient

log = logging.getLogger("watchdog.whatsapp")

MAX_BUTTON_REQUESTS = 3
# A slow answer is not left in silence: after this many seconds the person is told it is being worked on, and told again later with
# what has been looked at so far.
FIRST_PROGRESS_AFTER_S = 6.0
SECOND_PROGRESS_AFTER_S = 18.0
LATER_PROGRESS_AT_S = (35.0, 60.0, 90.0)  # a long look (several live reads of the server) says what it just looked at
WORKING = "Checking this now, please wait a moment. / Check kar raha hoon, thora intezar karein."
BUTTON_ID = re.compile(r"^(approve|reject):([0-9a-f]{4,32})$")
VERIFY_WORDS = {"verify", "confirm", "verify me", "confirm me"}

UNKNOWN = "I do not know this number yet. Add it in WatchDog under Settings (Your account or People), then write to me again."
NOT_CONFIRMED = "This number is added to a WatchDog account, but it is not confirmed yet. Reply VERIFY to confirm that it is yours."
CONFIRMED = "Your number is confirmed. You can ask me about your site in your own words, or type help."
TAKEN = "I cannot confirm this number: it is already confirmed on another WatchDog account."
CONTACT_NOTE = "Your number is set up to receive alerts from WatchDog. Only an owner of the account can ask questions or approve actions here."
OTHER_TYPE = "I can read text messages only. Please type your question, or approve CODE / reject CODE."
NO_ASSISTANT = "The assistant is not set up on this server (no OPENAI_API_KEY), but you can still type status, pending, approve CODE or reject CODE."


@dataclass(frozen=True)
class Inbound:
    wa_message_id: str
    phone: str  # international form, with the plus sign
    kind: str  # "text", "button" or "other"
    text: str = ""
    button_id: str | None = None


class Say:
    """Sends to one number and keeps a copy of everything sent."""

    def __init__(self, db: Any, client: WhatsAppClient, tenant_id: UUID | None, phone: str, now: datetime, reply_to: str | None = None):
        # `reply_to`: the person's message that is being answered. Every message sent here is shown as a reply to it, so when
        # several questions are asked one after the other each answer is tied to its own question.
        self.db, self.client, self.tenant_id, self.phone, self.now, self.reply_to = db, client, tenant_id, phone, now, reply_to
        self._lock = threading.Lock()

    def text(self, body: str) -> None:
        with self._lock:
            result = self.client.send_text(self.phone, body, reply_to=self.reply_to)
            self._keep(result, body, "text")

    def request_buttons(self, requests: list[dict[str, Any]]) -> None:
        """Each waiting request as a plain text message (no buttons, no template): the owner answers by typing approve or reject with the code."""
        for request in requests[:MAX_BUTTON_REQUESTS]:
            code = request["code"]
            params = request.get("params")
            body = (
                f"{owner_commands.describe(request['action'], request['target'], params)} on {request['site_name']}? "
                f"If you approve, {owner_commands.runs(request['action'], request['target'], params)}. "
                f"About {request['minutes_left']} min left.\n\nReply: approve {code}\nor: reject {code}"
            )
            self.text(body)

    def _keep(self, result: Any, body: str, kind: str) -> None:
        if not result.ok:
            # An authentication failure is logged as an error (with how to fix it) by the client; here the reply is simply kept as not sent.
            log.warning("a reply could not be sent: %s", "authentication" if getattr(result, "auth_error", False) else result.error)
        store.record(self.db, wa_message_id=result.wa_message_id, tenant_id=self.tenant_id, phone=self.phone, direction="out", body=body,
                     message_type=kind, status="sent" if result.ok else f"failed: {result.error}", now=self.now)


def _pick_site(db: Any, tenant_id: UUID, text: str) -> tuple[dict | None, str]:
    sites = db.table("sites").select("id,name,hostname").eq("tenant_id", str(tenant_id)).eq("status", "active").order("created_at").execute().data
    if not sites:
        return None, "You have no verified site yet. Add one in the dashboard first."
    if len(sites) == 1:
        return sites[0], ""
    lowered = text.lower()
    named = [s for s in sites if s["name"].lower() in lowered or s["hostname"].lower() in lowered]
    if len(named) == 1:
        return named[0], ""
    return None, "Which site do you mean? " + ", ".join(s["name"] for s in sites[:8])


def _make_llm(provider: Callable[[], AgentLLM], tenant_id: UUID) -> AgentLLM:
    """The account's model (the provider and model it chose in the dashboard); a test's replacement is called as it is."""
    from app.agent_api import make_llm  # here, not at the top: agent_api is a heavy module that imports a lot

    return make_llm(provider, tenant_id)


def _ask_agent(db: Any, provider: Callable[[], AgentLLM], user: CurrentUser, text: str, prior: list[tuple[str, str]], say: Say, now: datetime) -> None:
    site, problem = _pick_site(db, user.tenant_id, text)
    if site is None:
        say.text(problem)
        return
    decision = check_quota(db, user.tenant_id, now)
    if not decision.allowed:
        say.text(decision.message)
        return
    try:
        llm = _make_llm(provider, user.tenant_id)
    except HTTPException:
        say.text(NO_ASSISTANT)
        return
    site_id = UUID(site["id"])
    seen: list[str] = []  # what the agent has looked at so far, for the progress message
    finished = threading.Event()

    def progress(message: str) -> None:
        if not finished.is_set():  # never after the answer itself
            try:
                say.text(message)
            except Exception:  # noqa: BLE001 - a progress note must never break the answer
                log.exception("could not send a progress message")

    told = [0]  # how many steps the owner was already told about

    def later() -> None:
        # Only when something new was looked at since the last note: a note that says nothing new is noise.
        if len(seen) > told[0]:
            new, told[0] = seen[told[0]:], len(seen)
            progress("Still checking. Just looked at: " + "; ".join(new[-3:]) + ".")

    timers = [
        threading.Timer(FIRST_PROGRESS_AFTER_S, progress, args=(WORKING,)),
        threading.Timer(SECOND_PROGRESS_AFTER_S, lambda: (told.__setitem__(0, len(seen)), progress("Still working on it" + (f" (so far: {', '.join(seen[-4:])})" if seen else "") + ". This one takes a little longer."))),
        *(threading.Timer(after, later) for after in LATER_PROGRESS_AT_S),
    ]
    for timer in timers:
        timer.daemon = True
        timer.start()
    try:
        result = run_agent(
            text, ToolContext(db=db, tenant_id=user.tenant_id, site_id=site_id), llm,
            recorder=RunRecorder(db, user.tenant_id, site_id, channel="whatsapp"), site_name=site["name"], model=getattr(llm, "model", None) or get_settings().openai_model, history=prior,
            on_step=lambda step: seen.append(f"{step.tool}: {step.summary}"[:90] if getattr(step, "tool", None) else step.summary[:60]) if step.type == "tool" else None, model_review=False,
        )
    finally:
        finished.set()
        for timer in timers:
            timer.cancel()
    say.text(result.reply)
    # Every request this run created (a restart, a command, a file change) is sent on its own, with its code.
    if result.run_id:
        say.request_buttons(owner_commands.waiting(db, user.tenant_id, now, run_id=result.run_id))


def _unconfirmed(db: Any, sender: identity.Sender, text: str, say: Say, now: datetime) -> None:
    if " ".join(text.lower().split()).strip(" .!") not in VERIFY_WORDS:
        say.text(NOT_CONFIRMED)
        return
    if identity.verified_elsewhere(db, sender):
        say.text(TAKEN)
        return
    identity.confirm(db, sender, now)
    say.text(CONFIRMED if sender.kind == "owner" else "Your number is confirmed. WatchDog will send you alerts here.")


def handle_inbound(db: Any, client: WhatsAppClient, provider: Callable[[], AgentLLM], inbound: Inbound, now: datetime | None = None) -> None:
    """Handle one message. Never raises: a failure is logged and the person gets a short apology."""
    now = now or datetime.now(timezone.utc)
    phone = inbound.phone
    try:
        if store.seen_before(db, inbound.wa_message_id):
            return
        prior = store.history(db, phone, now)  # before this message is saved, so it is not shown twice
        sender = identity.find_sender(db, phone)
        tenant_id = sender.tenant_id if sender else None
        shown = inbound.text or (f"[button {inbound.button_id}]" if inbound.button_id else f"[{inbound.kind} message]")
        if not store.record(db, wa_message_id=inbound.wa_message_id, tenant_id=tenant_id, phone=phone, direction="in", body=shown, message_type=inbound.kind, now=now):
            return
        say = Say(db, client, tenant_id, phone, now, reply_to=inbound.wa_message_id)
        if sender is None:
            say.text(UNKNOWN)
            return
        if not sender.verified:
            _unconfirmed(db, sender, inbound.text, say, now)
            return
        if sender.kind == "contact":
            say.text(CONTACT_NOTE)
            return

        text = inbound.text.strip()
        if inbound.button_id:
            match = BUTTON_ID.match(inbound.button_id)
            text = f"{match.group(1)} {match.group(2)}" if match else ""
        if not text:
            say.text(OTHER_TYPE)
            return
        user = CurrentUser(id=sender.user_id, tenant_id=sender.tenant_id)  # type: ignore[arg-type]
        handled = owner_commands.handle(db, user, text, now, via="whatsapp")
        if handled is not None:
            say.text(handled.text)  # the list of waiting requests, with their codes, is already in this text
            owner_commands.record(db, user, text, handled, channel="whatsapp", now=now)
            return
        _ask_agent(db, provider, user, text, prior, say, now)
    except Exception:  # noqa: BLE001 - a webhook must not fail: Meta would deliver it again and again
        log.exception("could not handle a WhatsApp message")
        try:
            client.send_text(phone, "Something went wrong on my side. Please try again in a moment.")
        except Exception:  # noqa: BLE001
            log.exception("could not even send the apology")
