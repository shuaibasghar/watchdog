"""What the collector learned, once, about how the app is deployed on the server, and the runbooks it can run after an approval.

A runbook is a NAME ("app-shop", "shop-web-1") with the actions it supports (redeploy, rollback) and the commands in words, as the
collector wrote them from its fixed templates. The API never receives a command to run and never sends one: it sends the NAME of a
runbook, and the collector runs what is written on its own server (see collector/profile.py). The report is untrusted like everything
the collector sends: checked field by field, and anything not exactly as expected means NOTHING is stored.
"""

import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.redact import sanitize_log_line

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
FOLDER = re.compile(r"^[A-Za-z0-9 _.@+-]{1,60}$")
KINDS = frozenset({"app", "service"})
ACTIONS = ("redeploy", "rollback")
MAX_RUNBOOKS = 80
MAX_PROJECTS = 20
MAX_LINES = 8
MAX_LINE = 240
MAX_VERIFY = 40


def _plain_names(value: Any, limit: int) -> list[str] | None:
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(v, str) and NAME.fullmatch(v) for v in value):
        return None
    return list(value)


def clean_runbooks(raw: Any) -> dict[str, Any] | None:
    """The record to store, or None when the report is not exactly well formed."""
    if not isinstance(raw, dict) or not isinstance(raw.get("runbooks"), list) or not 0 < len(raw["runbooks"]) <= MAX_RUNBOOKS:
        return None
    projects = raw.get("projects", [])
    if not isinstance(projects, list) or len(projects) > MAX_PROJECTS:
        return None
    clean_projects = []
    for p in projects:
        if not (isinstance(p, dict) and isinstance(p.get("name"), str) and NAME.fullmatch(p["name"]) and isinstance(p.get("folder"), str) and FOLDER.fullmatch(p["folder"])):
            return None
        services = _plain_names(p.get("services", []), MAX_VERIFY)
        git = p.get("git")
        if services is None or not (git is None or (isinstance(git, dict) and isinstance(git.get("branch", ""), str) and isinstance(git.get("commit", ""), str) and isinstance(git.get("dirty", False), bool))):
            return None
        clean_projects.append({
            "name": p["name"], "folder": p["folder"], "services": services,
            "git": None if git is None else {"branch": sanitize_log_line(git.get("branch", ""), 60), "commit": re.sub(r"[^0-9a-f]", "", git.get("commit", "").lower())[:12], "dirty": git.get("dirty", False)},
        })
    clean = []
    for rb in raw["runbooks"]:
        if not (isinstance(rb, dict) and isinstance(rb.get("target"), str) and NAME.fullmatch(rb["target"]) and rb.get("kind") in KINDS):
            return None
        actions, commands, verify = rb.get("actions"), rb.get("commands"), _plain_names(rb.get("verify", []), MAX_VERIFY)
        project = rb.get("project", "")
        if not (isinstance(actions, list) and actions and all(a in ACTIONS for a in actions) and isinstance(commands, dict) and verify is not None and isinstance(project, str) and (project == "" or NAME.fullmatch(project))):
            return None
        lines: dict[str, list[str]] = {}
        for action in actions:
            shown = commands.get(action)
            if not (isinstance(shown, list) and 0 < len(shown) <= MAX_LINES and all(isinstance(x, str) for x in shown)):
                return None
            lines[action] = [sanitize_log_line(x, MAX_LINE) for x in shown]
        clean.append({"target": rb["target"], "kind": rb["kind"], "actions": sorted(set(actions)), "commands": lines, "verify": verify, "project": project})
    if len({r["target"] for r in clean}) != len(clean):
        return None
    return {"projects": clean_projects, "runbooks": clean}


def store_runbooks(db: Any, tenant_id: UUID, site_id: UUID, raw: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """Keep the newest report of the site (it replaces the old one: a runbook that is gone from the server is gone here too)."""
    record = clean_runbooks(raw)
    if record is None:
        return None
    db.table("site_runbooks").upsert(
        {"site_id": str(site_id), "tenant_id": str(tenant_id), **record, "reported_at": (now or datetime.now(timezone.utc)).isoformat()}, on_conflict="site_id",
    ).execute()
    return record


def load_runbooks(db: Any, tenant_id: UUID, site_id: UUID) -> list[dict[str, Any]]:
    rows = db.table("site_runbooks").select("runbooks").eq("site_id", str(site_id)).eq("tenant_id", str(tenant_id)).limit(1).execute().data
    return list(rows[0]["runbooks"]) if rows and isinstance(rows[0].get("runbooks"), list) else []
