"""The website's own libraries as the collector reported them, the scan of them against known security problems, and the incident.

The report is untrusted like everything the collector sends: checked field by field, and anything not exactly as expected means
NOTHING is stored (the sample still is). The tenant and the site come from the token. See app/osv.py for the lookup and
collector/libraries.py for how the list is read (lock files, nothing executed).
"""

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.db.client import get_supabase
from app.osv import SEVERITIES, OsvClient, OsvError
from app.rules.engine import Evaluation, Finding
from app.rules.store import apply_evaluation

log = logging.getLogger("watchdog.libraries")

ECOSYSTEMS = frozenset({"npm", "PyPI", "Packagist"})
MAX_PACKAGES = 2500
MAX_PROJECTS = 30
NAME = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9@/_.~+-]{0,213}$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~!-]{0,63}$")
INCIDENT_TYPE = "vulnerable_libraries"
RESCAN_AFTER = timedelta(hours=12)
MAX_SCANS_PER_ROUND = 5
MAX_FINDINGS_STORED = 200
ROUND_EVERY_SEC = 600
FIRST_ROUND_AFTER_SEC = 90
MAX_EXAMPLES = 5


def clean_libraries(raw: Any) -> dict[str, Any] | None:
    """The record to store, or None when the report is not exactly well formed."""
    if not isinstance(raw, dict):
        return None
    projects, packages, truncated = raw.get("projects"), raw.get("packages"), raw.get("truncated", False)
    if not isinstance(projects, list) or len(projects) > MAX_PROJECTS or not isinstance(packages, list) or len(packages) > MAX_PACKAGES or not isinstance(truncated, bool):
        return None
    clean_projects = []
    for project in projects:
        if not (isinstance(project, dict) and isinstance(project.get("name"), str) and 0 < len(project["name"]) <= 60 and project.get("ecosystem") in ECOSYSTEMS):
            return None
        count = project.get("packages")
        if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= MAX_PACKAGES:
            return None
        clean_projects.append({"name": re.sub(r"[^A-Za-z0-9 _.@/+-]", "", project["name"]) or "app", "ecosystem": project["ecosystem"], "packages": count})
    clean_packages = []
    for item in packages:
        if not (isinstance(item, list) and len(item) == 3 and all(isinstance(x, str) for x in item)):
            return None
        eco, name, version = item
        if eco not in ECOSYSTEMS or not NAME.fullmatch(name) or not VERSION.fullmatch(version):
            return None
        clean_packages.append([eco, name, version])
    return {"projects": clean_projects, "packages": clean_packages, "truncated": truncated}


def _hash(packages: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(sorted(packages)).encode()).hexdigest()


def store_libraries(db: Any, tenant_id: UUID, site_id: UUID, raw: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """Keep the newest list. A list that did not change keeps its earlier scan; a changed one is scanned again soon."""
    record = clean_libraries(raw)
    if record is None:
        return None
    digest = _hash(record["packages"])
    before = db.table("site_libraries").select("packages_hash,scanned_at,vulnerabilities").eq("site_id", str(site_id)).limit(1).execute().data
    same = bool(before) and before[0]["packages_hash"] == digest
    db.table("site_libraries").upsert(
        {
            "site_id": str(site_id), "tenant_id": str(tenant_id), "projects": record["projects"], "packages": record["packages"],
            "package_count": len(record["packages"]), "truncated": record["truncated"], "packages_hash": digest,
            "reported_at": (now or datetime.now(timezone.utc)).isoformat(),
            "scanned_at": before[0]["scanned_at"] if same else None, "vulnerabilities": before[0]["vulnerabilities"] if same else [],
        },
        on_conflict="site_id",
    ).execute()
    return record


def evaluate_libraries(findings: list[dict[str, Any]]) -> Evaluation:
    """Known security problems in the libraries open an incident (critical when one is serious); none closes it."""
    out = Evaluation()
    if not findings:
        out.clear.add(INCIDENT_TYPE)
        return out
    libraries = {(f["ecosystem"], f["package"], f["version"]) for f in findings}
    serious = [f for f in findings if f["severity"] in ("CRITICAL", "HIGH")]
    top = (serious or findings)[0]
    fix = f" (fixed in {top['fixed_in']})" if top.get("fixed_in") else ""
    examples = [
        {k: f.get(k) for k in ("package", "version", "severity", "fixed_in", "id")}
        for f in findings[:MAX_EXAMPLES]
    ]
    out.firing[INCIDENT_TYPE] = Finding(
        type=INCIDENT_TYPE,
        severity="critical" if serious else "warning",
        title=f"{len(libraries)} librar{'ies' if len(libraries) != 1 else 'y'} used by the site {'have' if len(libraries) != 1 else 'has'} known security problems ({len(serious)} serious), for example {top['package']} {top['version']}{fix}",
        evidence={"libraries": len(libraries), "serious": len(serious), "advisories": len(findings), "examples": examples},
    )
    return out


def scan_due(db: Any, osv: OsvClient, now: datetime | None = None, limit: int = MAX_SCANS_PER_ROUND) -> dict[str, int]:
    """Look up the sites whose list is new or was last scanned long ago."""
    now = now or datetime.now(timezone.utc)
    rows = db.table("site_libraries").select("site_id,tenant_id,packages,scanned_at").execute().data
    due = [r for r in rows if r["scanned_at"] is None or now - datetime.fromisoformat(str(r["scanned_at"]).replace("Z", "+00:00")) >= RESCAN_AFTER]
    counts = {"scanned": 0, "failed": 0}
    for row in due[:limit]:
        try:
            findings = osv.scan([(e, n, v) for e, n, v in row["packages"]])
        except OsvError as exc:
            counts["failed"] += 1
            log.warning("could not scan the libraries of site %s: %s", row["site_id"], exc)
            continue
        findings = sorted(findings, key=lambda f: -SEVERITIES.get(f["severity"], 0))[:MAX_FINDINGS_STORED]
        db.table("site_libraries").update({"scanned_at": now.isoformat(), "vulnerabilities": findings}).eq("site_id", row["site_id"]).execute()
        apply_evaluation(db, UUID(row["tenant_id"]), UUID(row["site_id"]), evaluate_libraries(findings))
        counts["scanned"] += 1
    return counts


async def library_loop() -> None:
    """Runs for as long as the API runs. A failed round is logged and the next one still happens."""
    if not get_settings().osv_enabled:
        log.info("library scans are switched off (OSV_ENABLED=false)")
        return
    await asyncio.sleep(FIRST_ROUND_AFTER_SEC)
    osv = OsvClient()
    while True:
        try:
            counts = await asyncio.to_thread(lambda: scan_due(get_supabase(), osv))
            if counts["scanned"] or counts["failed"]:
                log.info("library scan round: %s", counts)
        except Exception:
            log.exception("library scan round failed")
        await asyncio.sleep(ROUND_EVERY_SEC)
