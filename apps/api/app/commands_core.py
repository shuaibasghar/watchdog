"""The life of an action request, from "asked for" to "done".

    pending --approve--> approved --collector picks it up--> running --result--> done | failed
       |                    |                                   |
       +--reject--> rejected  +--not picked up in time--> expired  +--no result in time--> failed
       +--no answer in time--> expired

The model never moves a command forward: it can only create a `pending` one. An owner approves or
rejects, the collector picks up an approved one and reports back, and a timer closes whatever is stuck.
The policy check runs when the request is made, again when it is approved, and again when the collector
asks for work, because the site's settings can change in between. Every step is written to the audit log.

Every state change is a conditional update ("only if it is still pending"), so two people approving at
once, or an approval racing the expiry timer, cannot both win.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from postgrest.exceptions import APIError

from app import audit
from app.alert_settings import approval_window_for
from app.deps import CurrentSite
from app.policy.check import DEPLOY_ACTIONS, FREE_ACTIONS, ActionRequest, Limits, PolicyDecision
from app.policy.store import check_for_site
from app.redact import redact
from app.site_state import parse_timestamp

log = logging.getLogger("watchdog.commands")

UNIQUE_VIOLATION = "23505"

APPROVAL_WINDOW = timedelta(minutes=15)  # how long the owner has to answer
EXECUTION_WINDOW = timedelta(minutes=10)  # how long an approved action may wait for the collector
RUN_TIMEOUT = timedelta(minutes=5)  # how long a running action may take before it counts as failed
# A redeploy or a rollback runs the owner's own command, which may take a while: the collector allows it up to 20 minutes
# and then up to 10 more for the container and the site to be back, so 5 minutes would call a healthy deploy lost.
DEPLOY_RUN_TIMEOUT = timedelta(minutes=35)
MAX_REASON = 500
MAX_OUTPUT = 6000  # a command's output is shown to the owner in full detail, up to this
SWEEP_BATCH = 200


class CommandError(Exception):
    """A request that cannot be done. `status` is the HTTP status the API answers with."""

    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(CommandError):
    status = 404


class Conflict(CommandError):
    status = 409


class Denied(CommandError):
    """The policy check said no. The status depends on why."""

    def __init__(self, decision: PolicyDecision):
        super().__init__(decision.message)
        self.decision = decision
        self.status = {
            "site_not_found": 404,
            "duplicate_pending": 409,
            "already_in_progress": 409,
            "cooldown": 429,
            "daily_limit": 429,
        }.get(decision.code, 403)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def get_command(db: Any, tenant_id: UUID, command_id: UUID | str, site_id: UUID | None = None) -> dict[str, Any] | None:
    """The command, only if it belongs to the tenant (and to the site, when a site is given)."""
    query = db.table("commands").select("*").eq("id", str(command_id)).eq("tenant_id", str(tenant_id))
    if site_id is not None:
        query = query.eq("site_id", str(site_id))
    rows = query.limit(1).execute().data
    return rows[0] if rows else None


def _event_fields(command: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"action": command["action"], "target": command["target"], **extra}


# ---- asking for an action

def create_command(
    db: Any,
    tenant_id: UUID,
    site_id: UUID,
    request: ActionRequest,
    *,
    requested_by: str,
    actor: str,
    reason: str,
    run_id: UUID | str | None = None,
    incident_id: UUID | str | None = None,
    now: datetime | None = None,
    limits: Limits = Limits(),
) -> dict[str, Any]:
    """Make a `pending` command if the policy allows it. Nothing runs until an owner approves it."""
    now = _now(now)
    decision = check_for_site(db, tenant_id, site_id, request, now, limits)
    if not decision.allowed:
        if decision.code != "site_not_found":
            audit.write(
                db, tenant_id, site_id, "refused", actor, run_id=run_id, incident_id=incident_id,
                details=_event_fields({"action": request.action, "target": request.target}, code=decision.code, message=decision.message),
            )
        raise Denied(decision)

    row = {
        "tenant_id": str(tenant_id),
        "site_id": str(site_id),
        "incident_id": str(incident_id) if incident_id else None,
        "run_id": str(run_id) if run_id else None,
        "action": request.action,
        "target": request.target,
        "params": dict(request.params or {}),
        "status": "pending",
        "reason": redact(reason)[:MAX_REASON],
        "requested_by": requested_by,
        "requested_at": _iso(now),
        "expires_at": _iso(now + approval_window_for(db, tenant_id)),
    }
    try:
        command = db.table("commands").insert(row).execute().data[0]
    except APIError as exc:
        if exc.code != UNIQUE_VIOLATION:
            raise
        # Two requests for the same thing arrived together: the database lets only one in.
        raise Denied(PolicyDecision(False, "duplicate_pending", "The same request is already waiting or running.")) from exc

    audit.write(
        db, tenant_id, site_id, "proposed" if requested_by == "agent" else "requested", actor,
        command_id=command["id"], run_id=run_id, incident_id=incident_id,
        details=_event_fields(command, reason=reason, expires_at=row["expires_at"]),
    )
    return command


# ---- the owner decides

def _expire(db: Any, command: dict[str, Any], now: datetime, waiting_for: str) -> bool:
    updated = (
        db.table("commands")
        .update({"status": "expired"})
        .eq("id", command["id"])
        .eq("status", command["status"])
        .execute()
        .data
    )
    if updated:
        audit.write(
            db, command["tenant_id"], command["site_id"], "expired", audit.SYSTEM,
            command_id=command["id"], details=_event_fields(command, waiting_for=waiting_for),
        )
    return bool(updated)


def decide(
    db: Any,
    tenant_id: UUID,
    command_id: UUID,
    *,
    approve: bool,
    user_id: UUID,
    via: str = "dashboard",
    now: datetime | None = None,
    limits: Limits = Limits(),
) -> dict[str, Any]:
    """Approve or reject a pending command. Raises NotFound, Conflict or Denied."""
    now = _now(now)
    command = get_command(db, tenant_id, command_id)
    if command is None:
        raise NotFound("request not found")
    if command["status"] != "pending":
        raise Conflict(f"This request is already {command['status']}.")
    if parse_timestamp(command["expires_at"]) <= now:
        _expire(db, command, now, "approval")
        raise Conflict("This request expired. Ask again if it is still needed.")

    actor = audit.owner(user_id)
    site_id = UUID(command["site_id"])
    decided = {"decided_at": _iso(now), "decided_via": via, "decided_by": str(user_id)}

    if not approve:
        updated = db.table("commands").update({"status": "rejected", **decided}).eq("id", command["id"]).eq("status", "pending").execute().data
        if not updated:
            raise Conflict("This request was already decided.")
        audit.write(db, tenant_id, site_id, "rejected", actor, command_id=command["id"], details=_event_fields(command, via=via))
        return updated[0]

    # The rules are checked again: the site's settings may have changed since the request was made.
    decision = check_for_site(
        db, tenant_id, site_id, ActionRequest(command["action"], command["target"], command.get("params") or {}), now, limits,
        exclude_command_id=command["id"],
    )
    if not decision.allowed:
        audit.write(db, tenant_id, site_id, "refused", actor, command_id=command["id"], details=_event_fields(command, code=decision.code, stage="approval"))
        raise Denied(decision)

    try:
        updated = (
            db.table("commands")
            .update({"status": "approved", "approved_by": str(user_id), "approved_at": _iso(now), "expires_at": _iso(now + EXECUTION_WINDOW), **decided})
            .eq("id", command["id"])
            .eq("status", "pending")
            .execute()
            .data
        )
    except APIError as exc:
        if exc.code != UNIQUE_VIOLATION:
            raise
        raise Conflict("Another action on this site is still running. Wait for it to finish, then approve again.") from exc
    if not updated:
        raise Conflict("This request was already decided.")
    audit.write(db, tenant_id, site_id, "approved", actor, command_id=command["id"], details=_event_fields(command, via=via))
    return updated[0]


# ---- the collector asks for work

def claim_next(db: Any, site: CurrentSite, now: datetime | None = None, limits: Limits = Limits()) -> dict[str, Any] | None:
    """Hand the collector the approved command of its site, if any, and mark it running.

    Only what the collector needs to act is returned: an id, an action and a target. The collector
    checks its own allowlist as well before it runs anything.
    """
    now = _now(now)
    rows = (
        db.table("commands")
        .select("*")
        .eq("site_id", str(site.id))
        .eq("tenant_id", str(site.tenant_id))
        .eq("status", "approved")
        .order("approved_at", desc=False)
        .limit(5)
        .execute()
        .data
    )
    for command in rows:
        if parse_timestamp(command["expires_at"]) <= now:
            _expire(db, command, now, "collector")
            continue
        decision = check_for_site(
            db, site.tenant_id, site.id, ActionRequest(command["action"], command["target"], command.get("params") or {}), now, limits,
            exclude_command_id=command["id"],
        )
        if not decision.allowed:
            failed = (
                db.table("commands")
                .update({"status": "failed", "finished_at": _iso(now), "error": f"Blocked by policy: {decision.code}"})
                .eq("id", command["id"])
                .eq("status", "approved")
                .execute()
                .data
            )
            if failed:
                audit.write(db, site.tenant_id, site.id, "refused", audit.SYSTEM, command_id=command["id"], details=_event_fields(command, code=decision.code, stage="release"))
            continue
        started = db.table("commands").update({"status": "running", "started_at": _iso(now)}).eq("id", command["id"]).eq("status", "approved").execute().data
        if not started:
            continue  # another poll got it first
        audit.write(db, site.tenant_id, site.id, "started", audit.COLLECTOR, command_id=command["id"], details=_event_fields(command))
        params = command.get("params") if command["action"] in FREE_ACTIONS and isinstance(command.get("params"), dict) else {}
        return {"id": command["id"], "action": command["action"], "target": command["target"], "params": params}
    return None


def record_result(
    db: Any,
    site: CurrentSite,
    command_id: UUID,
    *,
    ok: bool,
    output: str | None = None,
    error: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The collector says how the action went. Repeating the same answer is fine; contradicting it is not."""
    now = _now(now)
    command = get_command(db, site.tenant_id, command_id, site.id)
    if command is None:
        raise NotFound("command not found")
    final = "done" if ok else "failed"
    if command["status"] == final:
        return command
    if command["status"] != "running":
        raise Conflict(f"This command is {command['status']}, not running.")

    # Text from the collector is untrusted: it is redacted and cut before it is stored or shown.
    clean_output = redact(output)[:MAX_OUTPUT] if output else None
    clean_error = redact(error)[:MAX_OUTPUT] if error else None
    updated = (
        db.table("commands")
        .update({"status": final, "finished_at": _iso(now), "result": {"output": clean_output}, "error": clean_error})
        .eq("id", command["id"])
        .eq("status", "running")
        .execute()
        .data
    )
    if not updated:
        again = get_command(db, site.tenant_id, command_id, site.id)
        if again and again["status"] == final:
            return again
        raise Conflict("This command is no longer running.")
    audit.write(
        db, site.tenant_id, site.id, "succeeded" if ok else "failed", audit.COLLECTOR, command_id=command["id"],
        details=_event_fields(command, output=clean_output, error=clean_error),
    )
    return updated[0]


# ---- closing what is stuck

def sweep(db: Any, now: datetime | None = None) -> dict[str, int]:
    """Expire requests nobody answered, approved ones the collector never picked up, and runs that never reported."""
    now = _now(now)
    counts = {"expired_unanswered": 0, "expired_unclaimed": 0, "timed_out": 0}

    for status, key, waiting in (("pending", "expired_unanswered", "approval"), ("approved", "expired_unclaimed", "collector")):
        rows = db.table("commands").select("*").eq("status", status).lt("expires_at", _iso(now)).limit(SWEEP_BATCH).execute().data
        counts[key] = sum(1 for c in rows if _expire(db, c, now, waiting))

    stuck = db.table("commands").select("*").eq("status", "running").lt("started_at", _iso(now - RUN_TIMEOUT)).limit(SWEEP_BATCH).execute().data
    for command in stuck:
        if command["action"] in DEPLOY_ACTIONS | FREE_ACTIONS and parse_timestamp(command["started_at"]) > now - DEPLOY_RUN_TIMEOUT:
            continue  # a deploy, or a command of the owner's, is allowed longer
        updated = (
            db.table("commands")
            .update({"status": "failed", "finished_at": _iso(now), "error": "The collector did not report a result in time."})
            .eq("id", command["id"])
            .eq("status", "running")
            .execute()
            .data
        )
        if updated:
            counts["timed_out"] += 1
            audit.write(db, command["tenant_id"], command["site_id"], "failed", audit.SYSTEM, command_id=command["id"], details=_event_fields(command, reason="no result in time"))
    return counts
