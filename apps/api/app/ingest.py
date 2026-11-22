import logging

from fastapi import APIRouter, Depends

from app.db.client import get_supabase
from app.deps import CurrentSite, get_current_site
from app.rules.store import run_rules
from app.schemas import MetricsIn

router = APIRouter()
log = logging.getLogger("watchdog.ingest")


@router.post("/ingest")
def ingest(
    payload: MetricsIn,
    site: CurrentSite = Depends(get_current_site),
) -> dict[str, str]:
    """Receive one metrics sample from a collector.

    The collector never talks to Supabase; it only holds a per-site token. This endpoint
    checks the token (see get_current_site) and writes with the service role key.
    """
    db = get_supabase()
    sample = payload.model_dump(mode="json")

    # site_id and tenant_id come from the token lookup, not from the request body.
    row = {"site_id": str(site.id), "tenant_id": str(site.tenant_id), **sample}

    # Retry-safe: (site_id, collected_at) is unique, so a re-sent sample is ignored.
    inserted = (
        db.table("metrics")
        .upsert(row, on_conflict="site_id,collected_at", ignore_duplicates=True)
        .execute()
    )

    # Only a new sample refreshes the live status, so a retried duplicate does not
    # overwrite newer data. One row per site; Realtime pushes the change to the dashboard.
    if inserted.data:
        status_row = {
            "site_id": str(site.id),
            "tenant_id": str(site.tenant_id),
            "is_up": sample["is_up"],
            "cpu_percent": sample["cpu_percent"],
            "ram_percent": sample["ram_percent"],
            "disk_percent": sample["disk_percent"],
            "response_time_ms": sample["response_time_ms"],
            "http_status": sample["http_status"],
            "last_collected_at": sample["collected_at"],
        }
        db.table("site_status").upsert(status_row, on_conflict="site_id").execute()

        # Open or close incidents from the newest samples. The sample is already saved, so a
        # failure here is logged and must never turn into an error for the collector: it would
        # retry a sample that was stored fine.
        try:
            run_rules(db, site.tenant_id, site.id)
        except Exception:
            log.exception("rule engine failed for site %s", site.id)

    return {"status": "ok"}
