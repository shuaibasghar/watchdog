import logging

from fastapi import APIRouter, Depends

from app.db.client import get_supabase
from app.alert_settings import thresholds_for
from app.deps import CurrentSite, get_current_site
from app.environment_store import store_environment
from app.libraries_store import store_libraries
from app.runbooks_store import store_runbooks
from app.logs_store import store_logs
from app.rules.store import apply_evaluation, run_rules
from app.schemas import MetricsIn
from app.site_state import parse_timestamp
from app.services_store import sync_services
from app.updates_store import evaluate_updates, store_updates
from app.traffic_store import traffic_columns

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
    if site.paused:
        # The owner paused this collector to save database space: nothing is written. The answer tells the collector
        # to wait longer between samples; it keeps asking, so it starts again by itself when the owner resumes it.
        return {"status": "paused"}

    db = get_supabase()
    # The containers and the log lines go to their own tables, not into the metrics row.
    sample = payload.model_dump(mode="json", exclude={"services", "logs", "traffic", "environment", "updates", "libraries", "runbooks"})

    # site_id and tenant_id come from the token lookup, not from the request body.
    row = {"site_id": str(site.id), "tenant_id": str(site.tenant_id), **sample, **traffic_columns(payload.traffic)}

    # Retry-safe: (site_id, collected_at) is unique, so a re-sent sample is ignored.
    inserted = (
        db.table("metrics")
        .upsert(row, on_conflict="site_id,collected_at", ignore_duplicates=True)
        .execute()
    )

    # Only a new sample refreshes the live status, so a retried duplicate does not
    # overwrite newer data. One row per site; Realtime pushes the change to the dashboard.
    if inserted.data:
        # A sample can arrive late (it was held back while another one got through). It belongs in the history, but the
        # live picture of the site must not go back to what it looked like earlier.
        shown = (
            db.table("site_status").select("last_collected_at").eq("site_id", str(site.id)).eq("tenant_id", str(site.tenant_id)).limit(1).execute().data
        )
        newest = parse_timestamp(shown[0]["last_collected_at"]) if shown and shown[0].get("last_collected_at") else None
        fresh = newest is None or payload.collected_at > newest

        status_row = {
            "site_id": str(site.id),
            "tenant_id": str(site.tenant_id),
            "is_up": sample["is_up"],
            "error_kind": sample["error_kind"],
            "cpu_percent": sample["cpu_percent"],
            "ram_percent": sample["ram_percent"],
            "disk_percent": sample["disk_percent"],
            "response_time_ms": sample["response_time_ms"],
            "http_status": sample["http_status"],
            "last_collected_at": sample["collected_at"],
        }
        if fresh:
            db.table("site_status").upsert(status_row, on_conflict="site_id").execute()

        # None means the collector could not read Docker this time: keep what is known. A failure here must not
        # fail the request either, for the same reason as the rules below.
        if fresh and payload.services is not None:
            try:
                sync_services(db, site.tenant_id, site.id, payload.services)
            except Exception:
                log.exception("could not store the services of site %s", site.id)

        # Error lines are stored for the agent to read. Like the services, a failure here must not fail the request.
        if payload.logs:
            try:
                store_logs(db, site.tenant_id, site.id, payload.logs)
            except Exception:
                log.exception("could not store the log lines of site %s", site.id)

        # What the collector found on the server. Like the lines above, a failure here must not fail the request.
        if fresh and payload.environment is not None:
            try:
                store_environment(db, site.tenant_id, site.id, payload.environment)
            except Exception:
                log.exception("could not store the environment of site %s", site.id)

        # The runbooks the collector learned (how the app is deployed). Names and words only; what runs stays on the server.
        if fresh and payload.runbooks is not None:
            try:
                store_runbooks(db, site.tenant_id, site.id, payload.runbooks)
            except Exception:
                log.exception("could not store the runbooks of site %s", site.id)

        # The website's own libraries. They are looked up in the vulnerability database a little later by the library job.
        if fresh and payload.libraries is not None:
            try:
                store_libraries(db, site.tenant_id, site.id, payload.libraries)
            except Exception:
                log.exception("could not store the libraries of site %s", site.id)

        # Package updates waiting on the server (sent every few hours). A security update waiting opens an incident, none closes it.
        if fresh and payload.updates is not None:
            try:
                record = store_updates(db, site.tenant_id, site.id, payload.updates)
                if record is not None:
                    apply_evaluation(db, site.tenant_id, site.id, evaluate_updates(record))
            except Exception:
                log.exception("could not store the package updates of site %s", site.id)

        # Open or close incidents from the newest samples. The sample is already saved, so a
        # failure here is logged and must never turn into an error for the collector: it would
        # retry a sample that was stored fine.
        try:
            run_rules(db, site.tenant_id, site.id, thresholds_for(db, site.tenant_id))
        except Exception:
            log.exception("rule engine failed for site %s", site.id)

    return {"status": "ok"}
