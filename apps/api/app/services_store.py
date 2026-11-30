"""Keeps the list of a site's containers and processes in step with what the collector last reported."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.schemas import ServiceIn


def sync_services(db: Any, tenant_id: UUID, site_id: UUID, services: list[ServiceIn], now: datetime | None = None) -> None:
    """Make `site_services` match the snapshot.

    A name that is no longer reported is deleted (the container was removed). A name whose state did not change
    keeps its `state_since`, so "stopped for 2 minutes" can be told; a new state starts the clock again. The clock
    is the API's, never the collector's.
    """
    now_text = (now or datetime.now(timezone.utc)).isoformat()
    site = str(site_id)
    existing = {r["name"]: r for r in db.table("site_services").select("name,state,state_since").eq("site_id", site).execute().data}

    for service in services:
        before = existing.get(service.name)
        since = before["state_since"] if before and before["state"] == service.state else now_text
        db.table("site_services").upsert(
            {
                "site_id": site,
                # From the token lookup, like everything else: never from the body.
                "tenant_id": str(tenant_id),
                "name": service.name,
                "kind": service.kind,
                "state": service.state,
                "health": service.health,
                "uptime_seconds": service.uptime_seconds,
                "restarts": service.restarts,
                "image": service.image,
                "state_since": since,
                "updated_at": now_text,
            },
            on_conflict="site_id,name",
        ).execute()

    gone = [name for name in existing if name not in {s.name for s in services}]
    if gone:
        db.table("site_services").delete().eq("site_id", site).in_("name", gone).execute()
