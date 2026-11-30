"""The action request endpoints.

Dashboard users (login): ask for an action, approve it, reject it.
The collector (per-site token): ask for the next approved command, report its result.

The browser never sends a tenant, and the collector never sends a site: both come from the database.
"""

import asyncio
import logging
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app import audit
from app import commands_core as core
from app.db.client import get_supabase
from app.deps import CurrentSite, CurrentUser, get_current_site, get_current_user
from app.whatsapp.notify import notify_command_result_in_background
from app.policy.check import ActionRequest

log = logging.getLogger("watchdog.commands")

router = APIRouter(prefix="/commands", tags=["commands"])
collector_router = APIRouter(prefix="/commands", tags=["collector"])

SWEEP_EVERY_SEC = 30


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: UUID
    action: str = Field(max_length=40)
    target: str = Field(max_length=100)


class ResultIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["done", "failed"]
    output: str | None = Field(None, max_length=10_000)
    error: str | None = Field(None, max_length=10_000)


def _public(command: dict[str, Any]) -> dict[str, Any]:
    """What the dashboard gets back: no internal fields."""
    keys = ("id", "site_id", "action", "target", "status", "reason", "requested_by", "requested_at", "expires_at", "decided_at", "decided_via")
    return {k: command.get(k) for k in keys}


def _raise(exc: core.CommandError) -> None:
    raise HTTPException(status_code=exc.status, detail=exc.message) from exc


# ---- dashboard

@router.post("", status_code=201)
def request_action(body: CommandIn, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    """The owner asks for an action with a button. It is only a request: nothing runs until it is approved."""
    try:
        command = core.create_command(
            get_supabase(), user.tenant_id, body.site_id, ActionRequest(body.action, body.target),
            requested_by="owner", actor=audit.owner(user.id), reason="Requested by the owner from the dashboard.",
        )
    except core.CommandError as exc:
        _raise(exc)
    return _public(command)


def _decide(command_id: UUID, user: CurrentUser, approve: bool) -> dict[str, Any]:
    try:
        return _public(core.decide(get_supabase(), user.tenant_id, command_id, approve=approve, user_id=user.id))
    except core.CommandError as exc:
        _raise(exc)
        raise  # unreachable, keeps the type checker content


@router.post("/{command_id}/approve")
def approve(command_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    return _decide(command_id, user, True)


@router.post("/{command_id}/reject")
def reject(command_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    return _decide(command_id, user, False)


# ---- collector

@collector_router.get("/next")
def next_command(site: CurrentSite = Depends(get_current_site)) -> dict[str, Any]:
    """The approved command for this site, or {"command": null}. Polled every few seconds."""
    return {"command": core.claim_next(get_supabase(), site)}


@collector_router.post("/{command_id}/result")
def report_result(command_id: UUID, body: ResultIn, site: CurrentSite = Depends(get_current_site)) -> dict[str, str]:
    try:
        db = get_supabase()
        before = core.get_command(db, site.tenant_id, command_id, site.id)
        command = core.record_result(db, site, command_id, ok=body.status == "done", output=body.output, error=body.error)
    except core.CommandError as exc:
        _raise(exc)
    # Told once, when the result first arrives (the collector may repeat it): the owner heard "approved, it runs next" and now hears how it went.
    if before is not None and before.get("status") == "running":
        notify_command_result_in_background(db, site.tenant_id, site.id, command, body.status == "done", command.get("result", {}).get("output") if isinstance(command.get("result"), dict) else None, command.get("error"))
    return {"status": command["status"]}


# ---- the timer

async def sweep_loop() -> None:
    """Closes what is stuck. A failed round is logged and tried again later."""
    while True:
        try:
            counts = await asyncio.to_thread(lambda: core.sweep(get_supabase()))
            if any(counts.values()):
                log.info("command sweep: %s", counts)
        except Exception:
            log.exception("command sweep failed")
        await asyncio.sleep(SWEEP_EVERY_SEC)
