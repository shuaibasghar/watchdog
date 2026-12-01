"""Loads what the policy check needs from the database, and runs the check."""

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.policy.check import (
    ActionRequest,
    Limits,
    PastCommand,
    PolicyDecision,
    SiteContext,
    check_action,
)
from app.site_state import parse_timestamp


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def site_context_from_row(row: dict[str, Any]) -> SiteContext:
    """The policy view of a `sites` row. Anything missing or odd means the safer answer."""
    settings = row.get("settings") if isinstance(row.get("settings"), dict) else {}
    return SiteContext(
        status=row.get("status") or "",
        runtime="pm2" if settings.get("runtime") == "pm2" else "docker",
        # Off unless the owner switched it on: only a literal true counts.
        actions_enabled=settings.get("actions_enabled") is True,
        allowed_targets=tuple([*_strings(settings.get("containers")), *_strings(settings.get("processes"))]),
        # Its own switch: only a literal true counts, and turning actions on does not turn this on.
        deploys_enabled=settings.get("deploys_enabled") is True,
    )


def load_site_context(db: Any, tenant_id: UUID, site_id: UUID) -> SiteContext | None:
    """The site, only if it belongs to the tenant. Another tenant's site looks like it does not exist."""
    rows = (
        db.table("sites")
        .select("status,settings")
        .eq("id", str(site_id))
        .eq("tenant_id", str(tenant_id))
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return None
    context = site_context_from_row(rows[0])
    # The runbooks the collector learned on the server (the whole app, each service) can be asked for without being typed into the list
    # by hand. This only widens WHICH NAMES may be asked for: the switches, the limits and the owner's approval apply as before, and the
    # collector still runs only what is written on its own server.
    try:
        learned = (
            db.table("site_runbooks").select("runbooks").eq("site_id", str(site_id)).eq("tenant_id", str(tenant_id)).limit(1).execute().data
        )
    except Exception:  # noqa: BLE001 - without the table (not migrated yet) only the typed list is used
        learned = []
    names = [r["target"] for r in (learned[0].get("runbooks") if learned and isinstance(learned[0].get("runbooks"), list) else []) if isinstance(r, dict) and isinstance(r.get("target"), str)]
    if names:
        from dataclasses import replace

        context = replace(context, allowed_targets=tuple(dict.fromkeys([*context.allowed_targets, *names])))
    return context


def load_past_commands(db: Any, tenant_id: UUID, site_id: UUID, now: datetime, exclude_id: str | None = None) -> list[PastCommand]:
    """Commands of the site from the last 24 hours, with the time each one last changed.

    `exclude_id` leaves one out: a command being approved must not count as a duplicate of itself."""
    since = (now - timedelta(hours=24)).isoformat()
    rows = (
        db.table("commands")
        .select("id,action,target,status,requested_at,approved_at,finished_at")
        .eq("tenant_id", str(tenant_id))
        .eq("site_id", str(site_id))
        .gte("requested_at", since)
        .execute()
        .data
    )
    commands = []
    for row in rows:
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        stamps = [parse_timestamp(row[k]) for k in ("finished_at", "approved_at", "requested_at") if row.get(k)]
        commands.append(PastCommand(action=row["action"], target=row["target"], status=row["status"], at=max(stamps)))
    return commands


def check_for_site(
    db: Any,
    tenant_id: UUID,
    site_id: UUID,
    request: ActionRequest,
    now: datetime | None = None,
    limits: Limits = Limits(),
    exclude_command_id: str | None = None,
) -> PolicyDecision:
    """Load the site and its recent commands, then run the check."""
    now = now or datetime.now(timezone.utc)
    site = load_site_context(db, tenant_id, site_id)
    if site is None:
        return PolicyDecision(False, "site_not_found", "That site does not exist in this account.")
    return check_action(request, site, load_past_commands(db, tenant_id, site_id, now, exclude_command_id), now, limits)
