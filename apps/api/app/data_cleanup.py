"""Clear the account's stored data to free database space. The login always stays.

Two levels, both only for the caller's own account (tenant):
- "data": every sample, log line, incident, agent run and step, action, chat message and audit row is deleted. The
  account, its sites (with their verified domain and collector token), the people allowed on WhatsApp and every setting
  stay, so the collector keeps working and new data starts to arrive at once.
- "everything": the sites go as well (with everything stored for them). Only the login, the account, its people and its
  settings stay; each site has to be added and verified again and its collector installed with a new token.

It cannot be undone, so the caller must type CLEAR (or DELETE EVERYTHING for the second level).
"""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from postgrest.types import CountMethod, ReturnMethod
from pydantic import BaseModel, ConfigDict, Field

from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user

log = logging.getLogger("watchdog.cleanup")

router = APIRouter(prefix="/account", tags=["account"])

# Children before parents (most of them also go by cascade, but deleting them first keeps each statement small).
# Not here, on purpose: tenants, tenant_members, profiles and people (the login and who may use WhatsApp), sites and
# domain_verifications (only at the second level), and api_policies (settings the owner wrote).
DATA_TABLES = (
    "audit_log",
    "agent_steps",
    "commands",
    "live_reads",
    "code_reads",
    "agent_runs",
    "incidents",
    "error_logs",
    "metrics",
    "site_services",
    "site_status",
    "site_libraries",
    "site_runbooks",
    "site_updates",
    "wa_messages",
    "phone_codes",
)
SITE_TABLES = ("api_policies", "domain_verifications", "sites")
CONFIRM = {"data": "CLEAR", "everything": "DELETE EVERYTHING"}


class ClearIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal["data", "everything"] = "data"
    confirm: str = Field(max_length=40)


@router.post("/clear-data")
def clear_data(body: ClearIn, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Delete the account's stored data. Returns how many rows each table lost, and which tables could not be cleared."""
    if body.confirm.strip().upper() != CONFIRM[body.level]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Type {CONFIRM[body.level]} to confirm.")

    db = get_supabase()
    tenant = str(user.tenant_id)
    tables = DATA_TABLES + (SITE_TABLES if body.level == "everything" else ())
    deleted: dict[str, int] = {}
    failed: list[str] = []
    for table in tables:
        try:
            # Minimal return: only the count comes back, not the deleted rows (they can be many).
            result = db.table(table).delete(count=CountMethod.exact, returning=ReturnMethod.minimal).eq("tenant_id", tenant).execute()
            deleted[table] = int(getattr(result, "count", None) or 0)
        except Exception:
            # One table must not stop the others; the owner sees which one is left and can try again.
            log.exception("could not clear %s for tenant %s", table, tenant)
            failed.append(table)

    if body.level == "data":
        # The site rows stay, but what the collector last told about the server is data too.
        try:
            db.table("sites").update({"environment": None}).eq("tenant_id", tenant).execute()
        except Exception:
            log.exception("could not clear the stored environment of tenant %s", tenant)

    # The audit log itself was just cleared, so this line in the server log is the record.
    log.warning("tenant %s data cleared (level=%s) by user %s: %s, failed=%s", tenant, body.level, user.id, deleted, failed)
    return {"level": body.level, "deleted": deleted, "total": sum(deleted.values()), "failed": failed}
