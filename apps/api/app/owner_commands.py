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
from app.action_text import CODE_LENGTH, code_of, describe, request_line, runs  # noqa: F401 - the words live in action_text; re-exported here
from app.deps import CurrentUser
from app.site_state import derive_site_state, parse_timestamp

MAX_COMMAND_LENGTH = 60
MAX_LISTED = 20

SIMPLE = {"help": "help", "?": "help", "menu": "help", "status": "status", "sites": "status", "pending": "pending", "approvals": "pending", "requests": "pending"}
# "logs", "logs api", "show logs", "logs bhejo": words around the word logs that mean nothing, and an optional container name.
LOG_FILLER = {
    "show", "send", "me", "give", "the", "please", "plz", "bhejo", "bhej", "do", "dikhao", "dikha", "de", "of", "from", "for", "ki", "ke", "ka", "last", "latest", "recent", "now", "abhi",
    # Roman Urdu / Hindi and English verbs and little words around "logs": none of them is a container name.
    "daikho", "dekho", "dekh", "dekhna", "daikhna", "dikhana", "dikhaye", "dikhayen", "check", "karo", "kro", "kar", "karna", "kijiye", "kijye", "batao", "bata", "batana", "mujhe", "mjhe",
    "mera", "meri", "mere", "my", "see", "view", "get", "fetch", "read", "nikalo", "lao", "chahiye", "chahye", "hain", "hai", "kya", "kia", "on", "in", "at", "to", "par", "pe", "per", "se",
    "whole", "full", "complete", "entire", "everything", "poori", "poora", "poore", "pura", "puri", "pure", "sakte", "sakta", "sakti", "skte", "skta", "ho", "can", "could", "you", "tell", "list", "mil", "milenge", "milengi",
    "ja", "jakar", "jaker", "jake", "ja-kar", "andar", "ka", "wali", "wale", "server", "site", "website", "vps", "error", "errors", "warning", "warnings", "all", "sab", "saare", "sare",
}
# A message that asks to remove something is never the logs command, whatever else it says.
LOG_DESTRUCTIVE = {"delete", "clear", "remove", "wipe", "erase", "rm", "truncate", "hata", "hatao", "mita", "mitao", "delet", "purge"}
LOG_WORDS = {"log", "logs"}
NAME_WORD = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
MAX_LOG_LINES = 12
MAX_LOG_LINE_CHARS = 220
MAX_LOG_REPLY_CHARS = 3400
DECISION = re.compile(r"^(approve|reject|deny)(?: ([0-9a-f]{4,32}))?$")

HELP = (
    "You can type:\n"
    "- status: how your sites are\n"
    "- pending: the requests waiting for you\n"
    "- logs (or logs NAME): the latest error and warning lines, with the container they came from\n"
    "- approve CODE or reject CODE: decide a request (the code is shown in the list)\n"
    "Or ask in your own words, for example: why is my site slow?"
)



@dataclass
class OwnerReply:
    text: str
    # The requests that are waiting, so the chat can show an Approve and a Reject button for each (like WhatsApp buttons).
    requests: list[dict[str, Any]] = field(default_factory=list)
    # Which command it was ("status", "approve"...), and for approve or reject the request that was decided (for the run record).
    command: str = ""
    decided: dict[str, Any] | None = None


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
    if LOG_DESTRUCTIVE & set(clean.split()):
        return None
    words = [w for w in clean.split() if w not in LOG_FILLER]
    if words and words[0] in LOG_WORDS and len(words) <= 2 and (len(words) == 1 or NAME_WORD.match(words[1])):
        return "logs", (words[1] if len(words) == 2 else None)
    return None


def _site_names(db: Any, tenant_id: UUID) -> dict[str, str]:
    return {s["id"]: s["name"] for s in db.table("sites").select("id,name").eq("tenant_id", str(tenant_id)).execute().data}


def _shape(command: dict[str, Any], names: dict[str, str], now: datetime) -> dict[str, Any]:
    left = max(0, int((parse_timestamp(command["expires_at"]) - now).total_seconds() // 60))
    return {
        "id": command["id"], "code": code_of(command["id"]), "site_id": command["site_id"], "site_name": names.get(command["site_id"], "Unknown site"),
        "action": command["action"], "target": command["target"], "reason": command.get("reason"), "expires_at": command["expires_at"], "minutes_left": left,
        "params": command.get("params") if isinstance(command.get("params"), dict) else {},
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
    lines = [
        f"- {r['code']}: {describe(r['action'], r['target'], r.get('params'))} on {r['site_name']} (about {r['minutes_left']} min left); "
        f"if approved, {runs(r['action'], r['target'], r.get('params'))}"
        for r in requests
    ]
    return "Waiting for you:\n" + "\n".join(lines) + "\nType approve CODE or reject CODE."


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


def _logs_text(db: Any, tenant_id: UUID, name: str | None) -> str:
    """The newest error and warning lines the collectors reported (already cleaned of secrets), newest first.

    These are real lines from the server's logs, as of the last sample (every 30 seconds or so). Only failures are collected, not
    the whole log, and what is shown is cut to fit a message."""
    sites = {s["id"]: s["name"] for s in db.table("sites").select("id,name").eq("tenant_id", str(tenant_id)).execute().data}
    if not sites:
        return "You have no sites yet. Add one on the Sites page."
    rows = db.table("error_logs").select("site_id,occurred_at,source,container_name,level,message").eq("tenant_id", str(tenant_id)).order("occurred_at", desc=True).limit(200).execute().data
    where = lambda r: (r.get("container_name") or r.get("source") or "log")  # noqa: E731
    note = ""
    if name:
        named = [r for r in rows if name in where(r).lower()]
        if named:
            rows = named
        elif rows:
            # Not a container we have lines from (it may be a word that is not a name at all): show everything, and say so.
            known = sorted({where(r) for r in rows})
            note = f"No lines from \"{name}\", so here is everything. Lines exist from: {', '.join(known[:10])}.\n"
            name = None
    if not rows:
        if name:
            return f"No error or warning lines from {name}."
        return "No error or warning lines in the logs. Only failures are collected, so a quiet log means nothing went wrong lately."
    several = len(sites) > 1
    lines, used = [], 0
    for row in rows[:MAX_LOG_LINES]:
        stamp = parse_timestamp(row["occurred_at"]).strftime("%d %b %H:%M")
        tag = f"{sites.get(row['site_id'], 'site')} / " if several else ""
        message = " ".join(str(row["message"]).split())[:MAX_LOG_LINE_CHARS]
        line = f"[{stamp} UTC] {tag}{where(row)} ({(row.get('level') or 'warning').lower()}): {message}"
        if used + len(line) > MAX_LOG_REPLY_CHARS:
            break
        lines.append(line)
        used += len(line)
    title = f"Latest lines from {name}" if name else "Latest error and warning lines"
    return f"{note}{title} (newest first):\n" + "\n".join(lines) + "\nOnly errors and warnings are collected, not the whole log."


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
        return OwnerReply(f"Rejected: {what}. Nothing was run.", waiting(db, user.tenant_id, now), command, chosen)
    return OwnerReply(
        f"Approved: {what}. The collector runs it next and checks that the site answers. You can follow it on the Approvals page.",
        waiting(db, user.tenant_id, now), command, chosen,
    )


def handle(db: Any, user: CurrentUser, text: Any, now: datetime | None = None, via: str = "dashboard") -> OwnerReply | None:
    """The reply to an owner command, or None when the message is not one (it goes to the assistant)."""
    parsed = parse(text)
    if parsed is None:
        return None
    reply = _handle(db, user, parsed, now or datetime.now(timezone.utc), via)
    reply.command = reply.command or parsed[0]
    return reply


def _handle(db: Any, user: CurrentUser, parsed: tuple[str, str | None], now: datetime, via: str) -> OwnerReply:
    command, code = parsed
    if command == "help":
        return OwnerReply(HELP)
    if command == "status":
        return OwnerReply(_status_text(db, user.tenant_id, now))
    if command == "pending":
        requests = waiting(db, user.tenant_id, now)
        return OwnerReply(_pending_text(requests), requests)
    if command == "logs":
        return OwnerReply(_logs_text(db, user.tenant_id, code))
    return _decide(db, user, command, code, now, via)


# ---- the record: a command is a message too, so it is saved like an answer of the assistant (Agent runs page)

STEP_TEXT = {
    "help": "listed what can be typed",
    "status": "read the status of every site",
    "pending": "listed the requests waiting for approval",
    "logs": "read the latest error and warning lines",
}


def record(db: Any, user: CurrentUser, text: str, reply: OwnerReply, *, channel: str, site_id: UUID | str | None = None, now: datetime | None = None) -> str | None:
    """Saves the message and what was done for it as a run with one step (handled by code, no model). Never raises.

    The site of the run is the site of the decided request, else the site the chat was about, else the account's first site
    (a run needs one). An account without a site has nothing to save it under, and nothing is saved.
    """
    from app.agent.recorder import RunRecorder
    from app.agent.schemas import TraceStep, Usage

    try:
        site = (reply.decided or {}).get("site_id") or (str(site_id) if site_id else None)
        if not site:
            rows = db.table("sites").select("id").eq("tenant_id", str(user.tenant_id)).limit(1).execute().data
            site = rows[0]["id"] if rows else None
        if not site:
            return None
        recorder = RunRecorder(db, user.tenant_id, UUID(str(site)), channel=channel)
        run_id = recorder.start(str(text))
        command = reply.command or "command"
        if reply.decided:
            d = reply.decided
            verb = "approved" if command == "approve" else "rejected"
            step = TraceStep(
                index=1, type="approval", tool=f"owner_command:{command}", args={"code": d.get("code"), "action": d.get("action"), "target": d.get("target")},
                summary=f"The owner {verb} request {d.get('code')}: {describe(d.get('action', ''), d.get('target', ''), d.get('params'))} on {d.get('site_name')}"
                + (". The collector runs it next." if verb == "approved" else ". Nothing runs."),
            )
        else:
            step = TraceStep(index=1, type="reply", tool=f"owner_command:{command}", summary=f"Handled in code, no AI model: {STEP_TEXT.get(command, reply.text[:120])}.")
        recorder.step(step)
        recorder.finish("answered", Usage(), 0.0, None, reply.text)
        return run_id
    except Exception:  # noqa: BLE001 - the record must never stop the reply
        import logging

        logging.getLogger("watchdog.owner_commands").exception("could not record an owner command")
        return None
