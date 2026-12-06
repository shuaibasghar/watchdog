"""Saves what the rule engine found: opens incidents for new problems and closes cleared ones."""

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from postgrest.exceptions import APIError
from pydantic import AwareDatetime, TypeAdapter

from app.rules.engine import Evaluation, Finding, Sample
from app.rules.security import PROBE_TYPE, merge_probe
from app.rules.thresholds import DEFAULT_THRESHOLDS, Thresholds
from app.whatsapp.notify import notify_in_background

log = logging.getLogger("watchdog.rules")

UNIQUE_VIOLATION = "23505"
# How many recent samples the rules get to look at. Must be at least the longest window.
SAMPLE_HISTORY = 16  # the trend rules look at 12; the attack rule needs its window and a baseline before it

_timestamp = TypeAdapter(AwareDatetime)

SAMPLE_COLUMNS = "collected_at,cpu_percent,ram_percent,disk_percent,response_time_ms,http_status,is_up,requests,request_seconds,top_path,top_path_requests,ssl_days_left"


def load_samples(db: Any, site_id: UUID) -> list[Sample]:
    """The newest samples of a site, oldest first."""
    rows = (
        db.table("metrics")
        .select(SAMPLE_COLUMNS)
        .eq("site_id", str(site_id))
        .order("collected_at", desc=True)
        .limit(SAMPLE_HISTORY)
        .execute()
        .data
    )
    samples = [
        Sample(
            collected_at=_timestamp.validate_python(row["collected_at"]),
            cpu_percent=row.get("cpu_percent"),
            ram_percent=row.get("ram_percent"),
            disk_percent=row.get("disk_percent"),
            response_time_ms=row.get("response_time_ms"),
            http_status=row.get("http_status"),
            is_up=row.get("is_up"),
            requests=row.get("requests"),
            request_seconds=row.get("request_seconds"),
            top_path=row.get("top_path"),
            top_path_requests=row.get("top_path_requests"),
            ssl_days_left=row.get("ssl_days_left"),
        )
        for row in rows
    ]
    return sorted(samples, key=lambda s: s.collected_at)


def _open_incidents(db: Any, site_id: UUID) -> dict[str, dict]:
    rows = db.table("incidents").select("id,type,status,title,severity,evidence").eq("site_id", str(site_id)).neq("status", "resolved").execute().data
    return {row["type"]: row for row in rows}


def open_incident(db: Any, tenant_id: UUID, site_id: UUID, finding: Finding) -> bool:
    """Create the incident. Returns False if one of this type is already open for the site."""
    row = {
        "tenant_id": str(tenant_id),
        "site_id": str(site_id),
        "type": finding.type,
        "severity": finding.severity,
        "title": finding.title,
        "evidence": finding.evidence,
    }
    try:
        db.table("incidents").insert(row).execute()
    except APIError as exc:
        # The database allows one unresolved incident per type per site. Two requests racing
        # for the same problem is not an error: the second one simply loses.
        if exc.code == UNIQUE_VIOLATION:
            return False
        raise
    return True


def resolve_incident(db: Any, incident_id: str, now: datetime | None = None) -> None:
    resolved_at = (now or datetime.now(timezone.utc)).isoformat()
    db.table("incidents").update({"status": "resolved", "resolved_at": resolved_at}).eq("id", incident_id).execute()


def apply_evaluation(db: Any, tenant_id: UUID, site_id: UUID, evaluation: Evaluation) -> None:
    """Open an incident for every firing problem that has none, close the ones that cleared."""
    if not evaluation.firing and not evaluation.clear:
        return
    open_now = _open_incidents(db, site_id)

    for type_, finding in evaluation.firing.items():
        if type_ not in open_now:
            if open_incident(db, tenant_id, site_id, finding):
                log.info("incident opened: site=%s type=%s", site_id, type_)
                notify_in_background(db, tenant_id, site_id, finding)  # WhatsApp, only when it is set up; never raises
        elif type_ == PROBE_TYPE:
            _grow_attack_incident(db, tenant_id, site_id, open_now[type_], finding)

    for type_ in evaluation.clear:
        existing = open_now.get(type_)
        if existing:
            resolve_incident(db, existing["id"])
            log.info("incident resolved: site=%s type=%s", site_id, type_)


def _grow_attack_incident(db: Any, tenant_id: UUID, site_id: UUID, existing: dict, finding: Finding) -> None:
    """An attack incident that is already open takes in what the newest check found: a new kind of attack (XSS while it was opened
    for SQL injection, a scanner, password guessing...) is added to its title and evidence, it becomes critical when a dangerous kind
    appears, and the owner is told again on WhatsApp about the new kind (not about more of the same)."""
    merged, new_kinds = merge_probe(existing.get("evidence"), finding)
    if merged.title == existing.get("title") and merged.evidence == existing.get("evidence"):
        return
    severity = "critical" if "critical" in (merged.severity, existing.get("severity")) else merged.severity
    db.table("incidents").update({"title": merged.title, "evidence": merged.evidence, "severity": severity}).eq("id", existing["id"]).execute()
    if new_kinds:
        log.info("attack incident grew: site=%s new kinds=%s", site_id, new_kinds)
        notify_in_background(db, tenant_id, site_id, Finding(type=merged.type, severity=severity, title=merged.title, evidence=merged.evidence))


def resolve_collector_offline(db: Any, site_id: UUID) -> None:
    """A new sample arrived, so the collector is not silent any more."""
    existing = _open_incidents(db, site_id).get("collector_offline")
    if existing:
        resolve_incident(db, existing["id"])
        log.info("incident resolved: site=%s type=collector_offline", site_id)


def run_rules(db: Any, tenant_id: UUID, site_id: UUID, thresholds: Thresholds = DEFAULT_THRESHOLDS, now: datetime | None = None) -> None:
    """Evaluate the newest samples and the reported containers of a site, and update its incidents."""
    from app.rules.engine import evaluate
    from app.rules.services import evaluate_services, merge

    services = db.table("site_services").select("name,kind,state,state_since,restarts").eq("site_id", str(site_id)).execute().data
    evaluation = merge(
        evaluate(load_samples(db, site_id), thresholds),
        evaluate_services(services, now or datetime.now(timezone.utc), thresholds),
    )
    # Signs of an attack and serious messages in the stored error lines of the last few minutes.
    from app.rules.security import WINDOW, evaluate_security

    current = now or datetime.now(timezone.utc)
    lines = (
        db.table("error_logs").select("occurred_at,level,http_status,path,message").eq("site_id", str(site_id))
        .gte("occurred_at", (current - WINDOW).isoformat()).order("occurred_at", desc=True).limit(500).execute().data
    )
    evaluation = merge(evaluation, evaluate_security(lines, current))
    apply_evaluation(db, tenant_id, site_id, evaluation)
    resolve_collector_offline(db, site_id)
