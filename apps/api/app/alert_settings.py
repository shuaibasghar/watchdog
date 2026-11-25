"""The account's alert settings: when the rule engine opens an incident, how long an approval waits, and quiet hours.

They are stored on the tenant (`tenants.alert_settings`) and read from there on every use, so a change takes effect on the next
sample. Anything stored that is not valid is ignored key by key and the default is used: a bad value in the database must not
stop the rule engine.

What each setting does today:
- `cpu_percent`, `ram_percent`, `disk_percent`, `slow_response_ms`: the limits of the rule engine for this account's sites
  (the open and close gap, windows and trends stay as they are).
- `approval_timeout_minutes`: how long a request for an action waits for the owner before it expires.
- `quiet_hours`: kept and shown, but only the WhatsApp sender will read it (it does not exist yet). Nothing is silenced in
  the dashboard, where alerts are always visible.
"""

import dataclasses
import logging
import re
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, model_validator

from app import audit
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds

log = logging.getLogger("watchdog.settings")

TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DEFAULT_APPROVAL_MINUTES = 15

DEFAULTS: dict[str, Any] = {
    "approval_timeout_minutes": DEFAULT_APPROVAL_MINUTES,
    "cpu_percent": int(DEFAULT_THRESHOLDS.cpu_percent),
    "ram_percent": int(DEFAULT_THRESHOLDS.ram_percent),
    "disk_percent": int(DEFAULT_THRESHOLDS.disk_percent),
    "slow_response_ms": DEFAULT_THRESHOLDS.slow_ms,
    "quiet_hours": {"enabled": False, "from": "22:00", "to": "07:00"},
}


class QuietHours(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    from_: StrictStr = Field(alias="from")
    to: StrictStr

    @model_validator(mode="after")
    def check(self) -> "QuietHours":
        if not TIME.match(self.from_) or not TIME.match(self.to):
            raise ValueError("Quiet hours need a start and an end time like 22:00.")
        if self.enabled and self.from_ == self.to:
            raise ValueError("Quiet hours start and end cannot be the same time.")
        return self


class AlertSettingsIn(BaseModel):
    """What the owner may set. Every number has a range, and nothing else is accepted."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    approval_timeout_minutes: int = Field(ge=1, le=120, strict=True)
    # Below 50 % the rule engine would call an ordinary day a problem; 100 turns the rule off for practical purposes.
    cpu_percent: int = Field(ge=50, le=100, strict=True)
    ram_percent: int = Field(ge=50, le=100, strict=True)
    disk_percent: int = Field(ge=50, le=100, strict=True)
    slow_response_ms: int = Field(ge=200, le=60_000, strict=True)
    quiet_hours: QuietHours


def _valid(raw: Any) -> dict[str, Any]:
    """The stored settings, with every key that is not valid replaced by its default."""
    base = dict(DEFAULTS)
    if not isinstance(raw, dict):
        return base
    for key in ("approval_timeout_minutes", "cpu_percent", "ram_percent", "disk_percent", "slow_response_ms"):
        try:
            AlertSettingsIn.model_validate({**DEFAULTS, key: raw[key]})
            base[key] = raw[key]
        except Exception:  # noqa: BLE001 - a missing or invalid key: the default stays
            pass
    try:
        quiet = QuietHours.model_validate(raw["quiet_hours"])
        base["quiet_hours"] = {"enabled": quiet.enabled, "from": quiet.from_, "to": quiet.to}
    except Exception:  # noqa: BLE001
        pass
    return base


def load(db: Any, tenant_id: UUID | str) -> dict[str, Any]:
    """The settings of an account. Never raises: on any problem the defaults are used."""
    try:
        rows = db.table("tenants").select("alert_settings").eq("id", str(tenant_id)).limit(1).execute().data
        return _valid(rows[0].get("alert_settings") if rows else None)
    except Exception:  # noqa: BLE001
        log.exception("could not read the alert settings of %s, using the defaults", tenant_id)
        return dict(DEFAULTS)


def thresholds_for(db: Any, tenant_id: UUID | str) -> Thresholds:
    s = load(db, tenant_id)
    return dataclasses.replace(
        DEFAULT_THRESHOLDS, cpu_percent=s["cpu_percent"], ram_percent=s["ram_percent"], disk_percent=s["disk_percent"], slow_ms=s["slow_response_ms"],
    )


def approval_window_for(db: Any, tenant_id: UUID | str) -> timedelta:
    return timedelta(minutes=load(db, tenant_id)["approval_timeout_minutes"])


# ---- the endpoints

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/alerts")
def read_alerts(user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    return load(get_supabase(), user.tenant_id)


@router.put("/alerts")
def change_alerts(body: AlertSettingsIn, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    db = get_supabase()
    settings = {**body.model_dump(by_alias=True, exclude={"quiet_hours"}), "quiet_hours": {"enabled": body.quiet_hours.enabled, "from": body.quiet_hours.from_, "to": body.quiet_hours.to}}
    db.table("tenants").update({"alert_settings": settings}).eq("id", str(user.tenant_id)).execute()
    # The audit log belongs to sites, so the change is written on each of the account's sites.
    for site in db.table("sites").select("id,name").eq("tenant_id", str(user.tenant_id)).execute().data:
        audit.write(db, user.tenant_id, site["id"], "alert_settings_changed", audit.owner(user.id), details={"site": site.get("name"), **{k: v for k, v in settings.items() if k != "quiet_hours"}, "quiet_hours_enabled": settings["quiet_hours"]["enabled"]})
    return load(db, user.tenant_id)
