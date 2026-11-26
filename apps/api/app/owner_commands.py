"""The few things an owner can do by typing, the same on every channel (the web chat now, WhatsApp later).

    help | status | pending | approve <code> | reject <code>

They are handled here, in plain code, BEFORE a message ever reaches the language model, and only when the whole message is one
of them. So the model can never approve or reject anything: an approval comes from the owner's own message (or button), checked
by the same code the Approvals page uses (`commands_core.decide`: the policy check again, the expiry, one decision only).

A code is the start of the request's id. Typing `approve` with no code only lists what is waiting, because a typed "yes" is too
easy to send by mistake or to send to the wrong request.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app import commands_core as core
from app.deps import CurrentUser
from app.site_state import derive_site_state, parse_timestamp

MAX_COMMAND_LENGTH = 40
CODE_LENGTH = 6
MAX_LISTED = 20

SIMPLE = {"help": "help", "?": "help", "menu": "help", "status": "status", "sites": "status", "pending": "pending", "approvals": "pending", "requests": "pending"}
DECISION = re.compile(r"^(approve|reject|deny)(?: ([0-9a-f]{4,32}))?$")

HELP = (
    "You can type:\n"
    "- status: how your sites are\n"
    "- pending: the requests waiting for you\n"
    "- approve CODE or reject CODE: decide a request (the code is shown in the list)\n"
    "Or ask in your own words, for example: why is my site slow?"
)

_ACTIONS = {
    "restart_container": "Restart the container {target}",
    "restart_pm2_process": "Restart the process {target}",
    "redeploy": "Redeploy {target}",
    "rollback": "Roll back {target}",
}


@dataclass
class OwnerReply:
    text: str
    # The requests that are waiting, so the chat can show an Approve and a Reject button for each (like WhatsApp buttons).
    requests: list[dict[str, Any]] = field(default_factory=list)


def parse(text: Any) -> tuple[str, str | None] | None:
    """(command, code) when the WHOLE message is a command, otherwise None (it is a question for the assistant)."""
    if not isinstance(text, str) or len(text) > MAX_COMMAND_LENGTH:
        return None
    clean = " ".join(text.lower().split()).strip(" .!")
    if clean in SIMPLE:
        return SIMPLE[clean], None
    match = DECISION.match(clean)
    if match:
        return ("reject" if match.group(1) == "deny" else match.group(1)), match.group(2)
    return None


def describe(action: str, target: str) -> str:
    return _ACTIONS.get(action, f"{action} {target}").format(target=target)


def code_of(command_id: str) -> str:
    return command_id.replace("-", "")[:CODE_LENGTH]


def _site_names(db: Any, tenant_id: UUID) -> dict[str, str]:
    return {s["id"]: s["name"] for s in db.table("sites").select("id,name").eq("tenant_id", str(tenant_id)).execute().data}


def _shape(command: dict[str, Any], names: dict[str, str], now: datetime) -> dict[str, Any]:
    left = max(0, int((parse_timestamp(command["expires_at"]) - now).total_seconds() // 60))
    return {
        "id": command["id"], "code": code_of(command["id"]), "site_id": command["site_id"], "site_name": names.get(command["site_id"], "Unknown site"),
        "action": command["action"], "target": command["target"], "reason": command.get("reason"), "expires_at": command["expires_at"], "minutes_left": left,
    }


def waiting(db: Any, tenant_id: UUID, now: datetime, run_id: str | None = None) -> list[dict[str, Any]]:
    """The requests of the account that wait for an answer and have not expired, oldest first."""
    query = db.table("commands").select("*").eq("tenant_id", str(tenant_id)).eq("status", "pending")
    if run_id is not None:
        query = query.eq("run_id", run_id)
    rows = [c for c in query.execute().data if parse_timestamp(c["expires_at"]) > now]
    rows.sort(key=lambda c: c.get("requested_at") or "")
    names = _site_names(db, tenant_id)
    return [_shape(c, names, now) for c in rows[:MAX_LISTED]]


def _pending_text(requests: list[dict[str, Any]]) -> str:
    if not requests:
        return "Nothing is waiting for you."
    lines = [f"- {r['code']}: {describe(r['action'], r['target'])} on {r['site_name']} (about {r['minutes_left']} min left)" for r in requests]
    return "Waiting for you:\n" + "\n".join(lines) + "\nType approve CODE or reject CODE, or press a button."


def _status_text(db: Any, tenant_id: UUID, now: datetime) -> str:
    sites = db.table("sites").select("id,name,hostname,status").eq("tenant_id", str(tenant_id)).execute().data
    if not sites:
        return "You have no sites yet. Add one on the Sites page."
    ids = [s["id"] for s in sites]
    statuses = {r["site_id"]: r for r in db.table("site_status").select("site_id,is_up,updated_at").in_("site_id", ids).execute().data}
    open_types: dict[str, list[str]] = {}
    for incident in db.table("incidents").select("site_id,type").eq("tenant_id", str(tenant_id)).neq("status", "resolved").execute().data:
        open_types.setdefault(incident["site_id"], []).append(incident["type"])
    lines = []
    for site in sites[:MAX_LISTED]:
        state = derive_site_state(site_status=site["status"], status_row=statuses.get(site["id"]), open_incident_types=open_types.get(site["id"], []), now=now)
        note = {"unknown": " (the collector is not reporting, so it cannot be seen)", "unverified": " (the domain is not verified yet)"}.get(state, "")
        extra = [t for t in open_types.get(site["id"], []) if t not in ("site_down", "slow_response")]
        lines.append(f"- {site['name']} ({site['hostname']}): {state}{note}" + (f", open: {', '.join(sorted(extra))}" if extra else ""))
    return "Your sites:\n" + "\n".join(lines)


def _decide(db: Any, user: CurrentUser, command: str, code: str | None, now: datetime, via: str = "dashboard") -> OwnerReply:
    requests = waiting(db, user.tenant_id, now)
    if code is None:
        # Never decides on a bare "approve": it shows what is waiting and asks for the code.
        if not requests:
            return OwnerReply("Nothing is waiting for you.")
        return OwnerReply(f"Which one? Type {command} and the code of the request.\n" + _pending_text(requests), requests)
    matches = [r for r in requests if r["id"].replace("-", "").startswith(code)]
    if not matches:
        return OwnerReply("No waiting request starts with that code. Type pending to see them.", requests)
    if len(matches) > 1:
        return OwnerReply("More than one request starts with that. Type more of the code.", matches)
    chosen = matches[0]
    try:
        core.decide(db, user.tenant_id, UUID(chosen["id"]), approve=command == "approve", user_id=user.id, via=via, now=now)
    except core.CommandError as exc:
        return OwnerReply(f"I could not do that: {exc.message}", waiting(db, user.tenant_id, now))
    what = f"{describe(chosen['action'], chosen['target'])} on {chosen['site_name']}"
    if command == "reject":
        return OwnerReply(f"Rejected: {what}. Nothing was run.", waiting(db, user.tenant_id, now))
    return OwnerReply(
        f"Approved: {what}. The collector runs it next and checks that the site answers. You can follow it on the Approvals page.",
        waiting(db, user.tenant_id, now),
    )


def handle(db: Any, user: CurrentUser, text: Any, now: datetime | None = None, via: str = "dashboard") -> OwnerReply | None:
    """The reply to an owner command, or None when the message is not one (it goes to the assistant)."""
    parsed = parse(text)
    if parsed is None:
        return None
    now = now or datetime.now(timezone.utc)
    command, code = parsed
    if command == "help":
        return OwnerReply(HELP)
    if command == "status":
        return OwnerReply(_status_text(db, user.tenant_id, now))
    if command == "pending":
        requests = waiting(db, user.tenant_id, now)
        return OwnerReply(_pending_text(requests), requests)
    return _decide(db, user, command, code, now, via)
