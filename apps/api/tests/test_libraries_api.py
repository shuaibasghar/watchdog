"""The website's libraries: the report is checked strictly, looked up in the vulnerability database, and a known problem becomes an incident."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from app.libraries_store import INCIDENT_TYPE, RESCAN_AFTER, clean_libraries, evaluate_libraries, scan_due, store_libraries
from app.osv import OsvClient, OsvError

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
TENANT, SITE = uuid.uuid4(), uuid.uuid4()
GOOD = {"projects": [{"name": "frontend", "ecosystem": "npm", "packages": 2}], "packages": [["npm", "express", "4.17.1"], ["npm", "left-pad", "1.3.0"]], "truncated": False}


# ---- the report

def test_a_well_formed_report_is_kept():
    assert clean_libraries(GOOD) == GOOD


@pytest.mark.parametrize(
    "bad",
    [
        None, "x", [], {}, {**GOOD, "truncated": "no"}, {**GOOD, "packages": [["npm", "a"]]}, {**GOOD, "packages": [["gem", "a", "1.0"]]},
        {**GOOD, "packages": [["npm", "bad name", "1.0"]]}, {**GOOD, "packages": [["npm", "a", "1.0; rm -rf /"]]}, {**GOOD, "packages": [["npm", "a", 1]]},
        {**GOOD, "projects": [{"name": "", "ecosystem": "npm", "packages": 1}]}, {**GOOD, "projects": [{"name": "x", "ecosystem": "rubygems", "packages": 1}]},
        {**GOOD, "projects": [{"name": "x", "ecosystem": "npm", "packages": True}]}, {**GOOD, "packages": [["npm", "a", "1.0"]] * 2501},
    ],
)
def test_anything_not_exactly_right_stores_nothing(bad):
    db = FakeDB()
    assert store_libraries(db, TENANT, SITE, bad) is None and db.rows("site_libraries") == []


def test_the_newest_list_replaces_the_old_and_an_unchanged_list_keeps_its_scan():
    db = FakeDB()
    store_libraries(db, TENANT, SITE, GOOD, NOW)
    [row] = db.rows("site_libraries")
    assert row["scanned_at"] is None and row["vulnerabilities"] == [] and row["package_count"] == 2 and row["tenant_id"] == str(TENANT)
    row["scanned_at"], row["vulnerabilities"] = NOW.isoformat(), [{"id": "GHSA-x"}]
    store_libraries(db, TENANT, SITE, {**GOOD, "packages": list(reversed(GOOD["packages"]))}, NOW)  # same libraries, another order
    assert db.rows("site_libraries")[0]["scanned_at"] and db.rows("site_libraries")[0]["vulnerabilities"] == [{"id": "GHSA-x"}]
    store_libraries(db, TENANT, SITE, {**GOOD, "packages": [["npm", "express", "4.19.2"]]}, NOW)  # a library changed: scanned again
    assert db.rows("site_libraries")[0]["scanned_at"] is None and db.rows("site_libraries")[0]["vulnerabilities"] == []


# ---- the database

DETAIL = {
    "id": "GHSA-rv95-896h-c2vc", "summary": "Express.js Open Redirect in malformed URLs",
    "database_specific": {"severity": "MODERATE"},
    "affected": [{"package": {"name": "express", "ecosystem": "npm"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.19.2"}]}]}],
}
SERIOUS = {"id": "GHSA-serious-0001", "summary": "Remote code execution", "database_specific": {"severity": "CRITICAL"},
           "affected": [{"package": {"name": "left-pad", "ecosystem": "npm"}, "ranges": [{"events": [{"fixed": "1.3.1"}]}]}]}


def osv_answering(batch=None, details=None, status=200, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.method, request.url.path, request.content))
        if status != 200:
            return httpx.Response(status, json={})
        if request.url.path == "/v1/querybatch":
            queries = json.loads(request.content)["queries"]
            return httpx.Response(200, json={"results": [(batch or {}).get(q["package"]["name"], {}) for q in queries]})
        vuln_id = request.url.path.rsplit("/", 1)[-1]
        found = (details or {}).get(vuln_id)
        return httpx.Response(200, json=found) if found else httpx.Response(404, json={})

    return OsvClient(httpx.Client(transport=httpx.MockTransport(handler)))


PACKAGES = [("npm", "express", "4.17.1"), ("npm", "left-pad", "1.3.0"), ("npm", "clean", "2.0.0")]
BATCH = {"express": {"vulns": [{"id": "GHSA-rv95-896h-c2vc"}]}, "left-pad": {"vulns": [{"id": "GHSA-serious-0001"}]}}
DETAILS = {"GHSA-rv95-896h-c2vc": DETAIL, "GHSA-serious-0001": SERIOUS}


def test_known_problems_come_back_with_severity_and_the_fixed_version_the_serious_first():
    found = osv_answering(BATCH, DETAILS).scan(PACKAGES)
    assert [(f["package"], f["severity"], f["fixed_in"]) for f in found] == [("left-pad", "CRITICAL", "1.3.1"), ("express", "MEDIUM", "4.19.2")]
    assert found[1]["summary"].startswith("Express.js Open Redirect") and found[1]["id"] == "GHSA-rv95-896h-c2vc"


def test_only_library_names_and_versions_are_sent_to_the_database():
    seen = []
    osv_answering(BATCH, DETAILS, seen=seen).scan(PACKAGES)
    body = [c for _, p, c in seen if p == "/v1/querybatch"][0].decode()
    assert json.loads(body) == {"queries": [{"package": {"name": n, "ecosystem": e}, "version": v} for e, n, v in PACKAGES]}
    assert {p for _, p, _ in seen} <= {"/v1/querybatch", "/v1/vulns/GHSA-rv95-896h-c2vc", "/v1/vulns/GHSA-serious-0001"}


def test_nothing_known_is_an_empty_list_and_an_advisory_that_cannot_be_read_is_still_listed_as_unknown_severity():
    assert osv_answering().scan(PACKAGES) == []
    unknown = osv_answering(BATCH, {}).scan(PACKAGES)
    assert {f["severity"] for f in unknown} == {"UNKNOWN"} and len(unknown) == 2


@pytest.mark.parametrize("status", [500, 429, 403])
def test_a_database_that_fails_raises_so_the_scan_is_tried_again_later(status):
    with pytest.raises(OsvError):
        osv_answering(status=status).scan(PACKAGES)


def test_an_answer_that_does_not_match_the_question_is_refused():
    client = OsvClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []}))))
    with pytest.raises(OsvError):
        client.scan(PACKAGES)


def test_odd_advisory_ids_are_never_used_in_a_request():
    seen = []
    batch = {"express": {"vulns": [{"id": "../../etc/passwd"}, {"id": "GHSA-ok-0001"}]}}
    osv_answering(batch, {"GHSA-ok-0001": DETAIL}, seen=seen).scan(PACKAGES)
    assert not any("passwd" in p for _, p, _ in seen)


# ---- the incident

def finding(package="express", version="4.17.1", severity="MEDIUM", fixed="4.19.2"):
    return {"id": "GHSA-x", "ecosystem": "npm", "package": package, "version": version, "severity": severity, "fixed_in": fixed, "summary": "s"}


def test_a_serious_problem_is_critical_and_names_the_library_and_its_fix():
    out = evaluate_libraries([finding("left-pad", "1.3.0", "CRITICAL", "1.3.1"), finding()])
    item = out.firing[INCIDENT_TYPE]
    assert item.severity == "critical" and "2 libraries used by the site have known security problems (1 serious)" in item.title
    assert "left-pad 1.3.0 (fixed in 1.3.1)" in item.title and item.evidence["examples"][0]["package"] == "left-pad"


def test_only_minor_problems_are_a_warning_and_none_closes_the_incident():
    assert evaluate_libraries([finding()]).firing[INCIDENT_TYPE].severity == "warning"
    out = evaluate_libraries([])
    assert out.firing == {} and out.clear == {INCIDENT_TYPE}


def due_db(scanned_at=None):
    db = FakeDB()
    store_libraries(db, TENANT, SITE, GOOD, NOW)
    db.rows("site_libraries")[0]["scanned_at"] = scanned_at
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active", "created_at": "2026-11-01T00:00:00+00:00"})
    return db


def test_a_new_list_is_scanned_and_the_problems_are_stored_and_become_an_incident(monkeypatch):
    sent = []
    monkeypatch.setattr("app.rules.store.notify_in_background", lambda *a, **k: sent.append(a))
    db = due_db()
    assert scan_due(db, osv_answering(BATCH, DETAILS), NOW) == {"scanned": 1, "failed": 0}
    row = db.rows("site_libraries")[0]
    assert row["scanned_at"] and [v["package"] for v in row["vulnerabilities"]] == ["left-pad", "express"]
    assert [(i["type"], i["severity"], i["status"]) for i in db.rows("incidents")] == [(INCIDENT_TYPE, "critical", "open")] and len(sent) == 1


def test_a_list_scanned_recently_is_left_alone_and_an_old_scan_is_repeated_and_can_close_the_incident():
    fresh = due_db((NOW - timedelta(hours=1)).isoformat())
    assert scan_due(fresh, osv_answering(BATCH, DETAILS), NOW) == {"scanned": 0, "failed": 0}
    old = due_db((NOW - RESCAN_AFTER - timedelta(minutes=1)).isoformat())
    scan_due(old, osv_answering(BATCH, DETAILS), NOW)
    assert [i["status"] for i in old.rows("incidents")] == ["open"]
    old.rows("site_libraries")[0]["scanned_at"] = (NOW - RESCAN_AFTER - timedelta(minutes=1)).isoformat()
    scan_due(old, osv_answering(), NOW)  # the libraries were updated: nothing known any more
    assert [i["status"] for i in old.rows("incidents")] == ["resolved"]


def test_a_database_that_is_down_changes_nothing_and_is_tried_again_next_round():
    db = due_db()
    assert scan_due(db, osv_answering(status=503), NOW) == {"scanned": 0, "failed": 1}
    assert db.rows("site_libraries")[0]["scanned_at"] is None and db.rows("incidents") == []


# ---- the tool and the migration

def test_the_security_tool_lists_the_libraries_with_known_problems_and_the_fix():
    from app.tools.base import ToolContext
    from app.tools.registry import run_tool

    db = due_db()
    scan_due(db, osv_answering(BATCH, DETAILS), NOW)
    db.rows("sites")[0]["settings"] = {}
    result = run_tool(ToolContext(db=db, tenant_id=TENANT, site_id=SITE, now=NOW), "get_security", {})
    assert result.ok
    libs = result.data["libraries"]
    assert libs["libraries_checked"] == 2 and libs["problems_in_all"] == 2 and libs["with_known_problems"][0]["fixed_in"] == "1.3.1"
    assert "OSV" in result.data["not_checked"] and "known problem" in result.summary


def test_the_migration_has_the_type_and_the_table_with_row_level_security():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0041_site_libraries.sql").read_text(encoding="utf-8")
    for needle in ("'vulnerable_libraries'", "create table public.site_libraries", "enable row level security", "private.user_tenant_ids()", "packages_hash"):
        assert needle in sql
