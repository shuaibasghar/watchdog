"""How the agent asks for an action. It only ever asks: an owner has to approve, and the policy check decides first.

What the agent may ask for is decided here, in code, not by the model:
- after a diagnosis it is sure enough about, only a restart, and only for causes a restart can fix;
- when the owner asks for an action in chat, only one of the four allowed actions, and only on a target
  that is on the site's allowed list (the policy check refuses anything else).
The model can still be wrong about a cause. The worst that can follow is a pending request that the owner
can reject, and that never runs without approval.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

from app import audit
from app.commands_core import APPROVAL_WINDOW, CommandError, Denied, create_command
from app.policy.check import ActionRequest
from app.site_state import parse_timestamp
from app.tools.base import ToolContext

log = logging.getLogger("watchdog.agent")

# Causes a restart can plausibly fix. Everything else (a database that is down, a full disk, a slow
# endpoint, a silent collector, a traffic spike) is not helped by restarting the app, so nothing is asked for.
RESTART_CAUSES = {"container_crash", "runaway_process", "memory_leak"}


@dataclass(frozen=True)
class Proposal:
    command_id: str
    action: str
    target: str
    expires_in_minutes: int


@dataclass(frozen=True)
class Refusal:
    code: str
    message: str


# A burst of server errors is most often a bad deploy, and going back to the last good version is what usually fixes it.
# It is only ever ASKED for: the owner approves it, and the policy check still needs the deploy switch to be on.
ROLLBACK_CAUSES = {"error_spike"}


def restart_action_for(cause: str, runtime: str) -> str | None:
    if cause not in RESTART_CAUSES:
        return None
    return "restart_pm2_process" if runtime == "pm2" else "restart_container"


def fix_action_for(cause: str, runtime: str) -> str | None:
    """The action to ask the owner about for a diagnosed cause: a restart, or a rollback for errors that follow a deploy."""
    if cause in ROLLBACK_CAUSES:
        return "rollback"
    return restart_action_for(cause, runtime)


def not_running(ctx: ToolContext) -> tuple[str, ...]:
    """Names of the reported containers and processes that are not running, from what the collector last reported."""
    try:
        rows = (
            ctx.db.table("site_services")
            .select("name,state")
            .eq("site_id", str(ctx.site_id))
            .eq("tenant_id", str(ctx.tenant_id))
            .neq("state", "running")
            .execute()
            .data
        )
    except Exception:
        log.exception("could not read the services of the site")
        return ()
    return tuple(r["name"] for r in rows)


def reported_names(ctx: ToolContext) -> tuple[str, ...]:
    """Every container and process the collector reports for the site (there is no allowed list to fill in any more)."""
    try:
        rows = ctx.db.table("site_services").select("name").eq("site_id", str(ctx.site_id)).eq("tenant_id", str(ctx.tenant_id)).execute().data
    except Exception:  # noqa: BLE001
        return ()
    return tuple(dict.fromkeys(r["name"] for r in rows if isinstance(r.get("name"), str)))


def candidates(ctx: ToolContext, listed: tuple[str, ...], *, named: bool) -> tuple[str, ...]:
    """The names a target is picked from: the site's own list first; a name the owner typed is also matched against every reported one."""
    if named:
        return tuple(dict.fromkeys([*listed, *reported_names(ctx)]))
    return listed or reported_names(ctx)


def live_line(ctx: ToolContext, target: str) -> str:
    """What the collector last reported about the target, in one line ('web: running for 3 h, 2 restarts'), or '' when it is not reported."""
    try:
        rows = (
            ctx.db.table("site_services").select("name,state,uptime_seconds,restarts,health")
            .eq("site_id", str(ctx.site_id)).eq("tenant_id", str(ctx.tenant_id)).eq("name", target).limit(1).execute().data
        )
    except Exception:  # noqa: BLE001
        return ""
    if not rows:
        return ""
    row = rows[0]
    state = row["state"]
    if state == "running" and row.get("uptime_seconds") is not None:
        minutes = row["uptime_seconds"] // 60
        state = f"running for {minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"running for {minutes} min"
    health = f", health {row['health']}" if row.get("health") else ""
    return f"{target} is {state}{health}, {row.get('restarts') or 0} restart(s) so far (as of the collector's last report)"


WHOLE_APP_WORDS = re.compile(r"(?i)\b(?:app|application|whole|entire|everything|all|poori|poora|pura|puri|saari|saara|sab|sabhi|project|stack|compose)\b")


def app_runbooks(ctx: ToolContext) -> list[dict[str, Any]]:
    """The whole-app runbooks the collector learned (kind app)."""
    try:
        rows = ctx.db.table("site_runbooks").select("runbooks").eq("site_id", str(ctx.site_id)).eq("tenant_id", str(ctx.tenant_id)).limit(1).execute().data
    except Exception:  # noqa: BLE001
        return []
    found = rows[0].get("runbooks") if rows else None
    return [r for r in found if isinstance(r, dict) and r.get("kind") == "app"] if isinstance(found, list) else []


def runbook_commands(ctx: ToolContext, action: str, target: str) -> list[str] | None:
    """The commands, in words, of the learned runbook this request is for, or None when it is not a learned runbook."""
    try:
        rows = ctx.db.table("site_runbooks").select("runbooks").eq("site_id", str(ctx.site_id)).eq("tenant_id", str(ctx.tenant_id)).limit(1).execute().data
    except Exception:  # noqa: BLE001
        return None
    for r in (rows[0].get("runbooks") if rows and isinstance(rows[0].get("runbooks"), list) else []):
        if isinstance(r, dict) and r.get("target") == target:
            shown = (r.get("commands") or {}).get(action)
            return [str(x) for x in shown] if isinstance(shown, list) and shown else None
    return None


def whole_app_target(ctx: ToolContext, action: str, named: str | None, question: str) -> tuple[str | None, str]:
    """For a redeploy or a rollback of the whole app: the runbook to ask for. Returns (target, problem).

    The owner named it ("app-shop" or the project's name), or said "the whole app" and there is exactly one; with no target at all and a
    single learned app, that app is what a redeploy or a rollback means. A restart is per container: there is no restart of the app."""
    apps = [a for a in app_runbooks(ctx) if action in (a.get("actions") or [])]
    if not apps:
        return None, ""
    by_name = {a["target"]: a for a in apps}
    if named:
        for a in apps:
            if named.strip().lower() in (a["target"].lower(), str(a.get("project", "")).lower()):
                return a["target"], ""
        if named.strip().lower().startswith("app-"):
            # An app that was named but that the collector never reported is NOT replaced by the one app there is.
            return None, f"There is no app named {named.strip()[:60]}. The apps found are: {', '.join(by_name)}."
    asks_for_app = bool(WHOLE_APP_WORDS.search(question)) or not named
    if asks_for_app and len(by_name) == 1:
        return next(iter(by_name)), ""
    if asks_for_app and not named:
        return None, f"Several apps were found ({', '.join(by_name)}). Tell me which one."
    return None, ""


def pick_target(allowed: tuple[str, ...], named: str | None, down: tuple[str, ...] = ()) -> tuple[str | None, str]:
    """The target to ask about. Returns (target, problem).

    The one the owner named; else the only one allowed; else, when several are allowed, the only allowed one that is
    really not running (from the collector's report, not from the model). Anything else is a question for the owner."""
    if named:
        named = named.strip()
        if named in allowed:
            return named, ""
        # "backend" for shop-backend-1: the one allowed name it fits (the request then states the exact name before approval).
        low = named.lower()
        for group in ([a for a in allowed if a.lower() == low], [a for a in allowed if low in a.lower()]):
            if len(group) == 1:
                return group[0], ""
            if len(group) > 1:
                return None, f"Several allowed ones match {named[:60]}: {', '.join(group)}. Tell me which one."
        # Anything else goes to the policy check as it is, which refuses a target that is not allowed (and says so).
        return named, ""
    if len(allowed) == 1:
        return allowed[0], ""
    broken = [name for name in down if name in allowed]
    if len(allowed) > 1 and len(broken) == 1:
        return broken[0], ""
    if not allowed:
        return None, "No container or process is on this site's allowed list, so I cannot ask for an action. The owner can add one in Settings."
    return None, f"Several are allowed ({', '.join(allowed)}) and I cannot tell which one to act on. Tell me which one."


def incident_for(evidence: dict[str, dict[str, Any]]) -> str | None:
    """The open incident a proposal belongs to, from what the status check saw (the critical one first)."""
    for item in evidence.values():
        if item.get("tool") == "get_status" and item.get("ok"):
            incidents = (item.get("data") or {}).get("open_incidents") or []
            incidents = sorted(incidents, key=lambda i: i.get("severity") != "critical")
            if incidents:
                return incidents[0].get("id")
    return None


def ask_for_action(
    ctx: ToolContext,
    action: str,
    target: str,
    *,
    reason: str,
    run_id: str | None,
    incident_id: str | None,
) -> Proposal | Refusal:
    """Create the pending request, or say why not. Never raises."""
    try:
        command = create_command(
            ctx.db, ctx.tenant_id, ctx.site_id, ActionRequest(action, target),
            requested_by="agent", actor=audit.AGENT, reason=reason, run_id=run_id, incident_id=incident_id, now=ctx.now,
        )
    except Denied as exc:
        return Refusal(exc.decision.code, exc.message)
    except CommandError as exc:
        return Refusal("error", exc.message)
    except Exception:
        log.exception("could not create an action request")
        return Refusal("error", "I could not create the request just now.")
    # The time the account allows for an answer is on the request itself.
    try:
        waits = parse_timestamp(command["expires_at"]) - parse_timestamp(command["requested_at"])
        minutes = max(1, round(waits.total_seconds() / 60))
    except Exception:  # noqa: BLE001
        minutes = int(APPROVAL_WINDOW.total_seconds() // 60)
    return Proposal(command["id"], action, target, minutes)


def note_for(proposal: Proposal | None, refusal: Refusal | None) -> str:
    """What the reply writer is told about the request, in plain words."""
    if proposal and proposal.action.startswith(("stop_", "start_")):
        return (
            f"I asked the owner to approve: {proposal.action} on {proposal.target}, as they asked. Nothing has been done yet. "
            f"It only runs if the owner approves, and the request expires in {proposal.expires_in_minutes} minutes. "
            + ("Say plainly that stopping it takes down whatever it serves until it is started again. " if proposal.action.startswith("stop_") else "")
            + "End the answer with a short question: should I run it? The request and its code are sent after the answer."
        )
    if proposal:
        return (
            f"I asked the owner to approve: {proposal.action} on {proposal.target}. Nothing has been done. "
            f"It only runs if the owner approves, and the request expires in {proposal.expires_in_minutes} minutes. "
            "End the answer with a short question: should I run it, since it may fix this (say 'may', it is not certain)? "
            "The request and its code are sent after the answer."
        )
    if refusal:
        return f"I could not ask for an action: {refusal.message}"
    return ""
