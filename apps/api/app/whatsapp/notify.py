"""Telling the owners about a new incident on WhatsApp, with a plain text message and no template.

That is only possible while a person's 24 hour window is open (they wrote to the WatchDog number within the last 24 hours).
A person whose window is closed is NOT messaged: the alert is written down as "not sent: window closed" so the dashboard can
show it, and the next time they write, `status` or `pending` tells them what is going on. Nothing is sent through a template.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from uuid import UUID

from app.agent.taxonomy import TYPE_TIPS
from app.config import get_settings
from app.whatsapp import identity, store
from app.whatsapp.client import WhatsAppClient, client_from_settings

log = logging.getLogger("watchdog.whatsapp")

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wa-notify")


def alert_text(site_name: str, title: str, severity: str, tip: str | None = None, lines: list[str] | None = None) -> str:
    # The tip is written by a person (agent/taxonomy.py), one line, so the alert says what to do and not only what happened.
    shown = "".join(f"\n- {line}" for line in (lines or [])[:5])
    extra = f"\nTip: {tip}" if tip else ""
    return f"ALERT ({severity}) on {site_name}: {title}{shown}{extra}\nAsk me \"why?\" or \"full detail\" and I will look into it, or type status."


def notify_finding(db: Any, tenant_id: UUID, site_id: UUID, finding: Any, *, client: WhatsAppClient | None = None, now: datetime | None = None) -> dict[str, int]:
    """Send the alert to every confirmed number of the account whose window is open. Returns how many were sent and held back."""
    client = client or client_from_settings(get_settings())
    if client is None:
        return {"sent": 0, "window_closed": 0, "failed": 0}
    sites = db.table("sites").select("name").eq("id", str(site_id)).limit(1).execute().data
    evidence = getattr(finding, "evidence", None)
    lines = [str(x) for x in evidence.get("examples") or []] if isinstance(evidence, dict) and isinstance(evidence.get("examples"), list) else []
    text = alert_text(sites[0]["name"] if sites else "your site", finding.title, finding.severity, TYPE_TIPS.get(getattr(finding, "type", "")), lines)
    return send_to_account(db, tenant_id, text, client=client, now=now)


def send_to_account(db: Any, tenant_id: UUID, text: str, *, client: WhatsAppClient, now: datetime | None = None, message_type: str = "alert") -> dict[str, int]:
    """Plain text to every confirmed number of the account whose 24 hour window is open; the others are kept as 'not sent'."""
    sent = closed = failed = 0
    seen: set[str] = set()
    for person in identity.recipients(db, tenant_id):
        if person.phone in seen:
            continue
        seen.add(person.phone)
        if store.window_closes_at(db, person.phone, now) is None:
            store.record(db, wa_message_id=None, tenant_id=tenant_id, phone=person.phone, direction="out", body=text, message_type=message_type,
                         status="not sent: the 24 hour window is closed", now=now)
            closed += 1
            continue
        result = client.send_text(person.phone, text)
        store.record(db, wa_message_id=result.wa_message_id, tenant_id=tenant_id, phone=person.phone, direction="out", body=text, message_type=message_type,
                     status="sent" if result.ok else f"failed: {result.error}", now=now)
        if result.ok:
            sent += 1
        elif result.window_closed:
            closed += 1
        else:
            failed += 1
    return {"sent": sent, "window_closed": closed, "failed": failed}


def command_result_text(site_name: str, action: str, target: str, ok: bool, output: str | None, error: str | None) -> str:
    """What the owner is told when the collector has finished an approved action (they were told it had been started)."""
    what = {"run_command": "the command", "write_file": "the file change"}.get(action, f"{action.replace('_', ' ')} on {target}")
    if ok:
        detail = f"\n{output.strip()[:3000]}" if output and output.strip() else ""
        return f"Done on {site_name}: {what} finished.{detail}\nType status to see how the site is now."
    reason = f" Reason: {error.strip()[:3000]}" if error and error.strip() else ""
    return f"It did not work on {site_name}: {what} failed.{reason}\nNothing else was changed. Ask me why, or type status."


def notify_command_result_in_background(db: Any, tenant_id: UUID, site_id: UUID, command: dict[str, Any], ok: bool, output: str | None, error: str | None) -> None:
    """Tell the owner how an approved action went. Does nothing when WhatsApp is not set up; never raises."""
    if not (get_settings().whatsapp_access_token and get_settings().whatsapp_phone_number_id):
        return

    def work() -> None:
        try:
            client = client_from_settings(get_settings())
            if client is None:
                return
            sites = db.table("sites").select("name").eq("id", str(site_id)).limit(1).execute().data
            send_to_account(db, tenant_id, command_result_text(sites[0]["name"] if sites else "your site", command["action"], command["target"], ok, output, error), client=client)
        except Exception:  # noqa: BLE001
            log.exception("could not tell the owner how the action went")

    _pool.submit(work)


def notify_in_background(db: Any, tenant_id: UUID, site_id: UUID, finding: Any) -> None:
    """Called when an incident opens. Does nothing when WhatsApp is not set up; never raises and never slows down the ingest."""
    settings = get_settings()
    if not (settings.whatsapp_access_token and settings.whatsapp_phone_number_id):
        return

    def work() -> None:
        try:
            notify_finding(db, tenant_id, site_id, finding)
        except Exception:  # noqa: BLE001
            log.exception("could not send the alert on WhatsApp")

    _pool.submit(work)
