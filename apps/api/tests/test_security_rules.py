"""Security signs in the logs, serious log messages, and package updates: found by plain rules, shown as incidents."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.rules.security import LOG_ALERT_TYPE, LOGIN_FAILURES, PROBE_HITS, PROBE_TYPE, evaluate_security
from app.updates_store import INCIDENT_TYPE, clean_updates, evaluate_updates, store_updates

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def row(path=None, message="x", status=404, minutes_ago=1, level="warning"):
    return {"occurred_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(), "path": path, "message": message, "http_status": status, "level": level}


def test_a_quiet_log_opens_nothing_and_clears_both():
    out = evaluate_security([row("/", status=200), row("/about", status=404)], NOW)
    assert out.firing == {} and out.clear == {PROBE_TYPE, LOG_ALERT_TYPE, "app_errors"}


def test_new_error_and_warning_lines_open_a_notice_with_the_lines_grouped():
    lines = [row("", status=None, message=f"TypeError: x is undefined at /app/a.js:{n}", level="error") for n in (10, 11, 12)]
    lines.append(row("", status=None, message="deprecated option used", level="warning"))
    lines.append(row("/x", status=502, message="upstream failed", level=None))
    out = evaluate_security(lines, NOW)
    finding = out.firing["app_errors"]
    assert "New errors in the logs: 5 lines of 3 kinds" in finding.title
    assert any("TypeError: x is undefined" in e and "(x3)" in e for e in finding.evidence["examples"])
    # Info lines and requests that answered are not errors.
    assert "app_errors" not in evaluate_security([row("", status=None, message="started", level="info"), row("/", status=404)], NOW).firing


def test_a_few_odd_requests_are_not_a_probe_but_a_run_of_them_is():
    few = [row("/wp-login.php") for _ in range(PROBE_HITS - 1)]
    assert PROBE_TYPE not in evaluate_security(few, NOW).firing
    many = [row(p) for p in ("/wp-login.php", "/.env", "/.git/config", "/phpmyadmin/", "/wp-admin/x")]
    finding = evaluate_security(many, NOW).firing[PROBE_TYPE]
    assert finding.severity == "warning" and "probing" in finding.title and finding.evidence["probe_requests"] == 5
    assert "/.env" in finding.evidence["examples"]


def test_an_attack_string_is_critical_at_once_and_the_query_is_not_shown_as_a_page():
    sql = "/search?q=1' or '1'='1"
    finding = evaluate_security([row(sql, message="GET " + sql + " returned 400")], NOW).firing[PROBE_TYPE]
    assert finding.severity == "critical" and "Attack strings" in finding.title
    assert all("?" not in e for e in finding.evidence["examples"])


@pytest.mark.parametrize("text", ["/a?x=<script>alert(1)</script>", "/x?u=${jndi:ldap://evil/a}", "/?id=1 UNION SELECT password FROM users", "/run?c=;cat /etc/passwd"])
def test_other_attack_strings_are_found(text):
    assert PROBE_TYPE in evaluate_security([row(text)], NOW).firing


def test_many_failed_logins_are_found():
    rows = [row("/login", status=401) for _ in range(LOGIN_FAILURES)]
    finding = evaluate_security(rows, NOW).firing[PROBE_TYPE]
    assert "failed logins" in finding.title and finding.evidence["failed_logins"] == LOGIN_FAILURES
    assert PROBE_TYPE not in evaluate_security(rows[:-1], NOW).firing


def test_a_normal_config_json_is_not_a_probe():
    assert PROBE_TYPE not in evaluate_security([row("/config.json") for _ in range(10)], NOW).firing


def test_old_lines_do_not_count_so_an_attack_that_stopped_clears():
    old = [row("/.env", minutes_ago=40) for _ in range(30)]
    out = evaluate_security(old, NOW)
    assert PROBE_TYPE not in out.firing and PROBE_TYPE in out.clear


@pytest.mark.parametrize(
    "message,name,severity",
    [
        ("Out of memory: Killed process 4021 (node)", "ran out of memory", "critical"),
        ("write failed: No space left on device", "disk is full", "critical"),
        ("accept4: too many open files", "too many open files", "warning"),
        ("Segmentation fault (core dumped)", "crashed", "warning"),
        ("sshd: Failed password for invalid user admin", "failed logins", "warning"),
        ("tls handshake error from 10.0.0.1", "certificate problem", "warning"),
        ("could not connect to server: Connection refused", "database cannot be reached", "warning"),
    ],
)
def test_serious_messages_are_named_in_plain_words(message, name, severity):
    finding = evaluate_security([row(None, message=message, status=None, level="error")], NOW).firing[LOG_ALERT_TYPE]
    assert name in finding.title and finding.severity == severity and finding.evidence["examples"]


def test_secrets_in_an_example_are_hidden():
    message = "Out of memory while handling Authorization: Bearer abcdef1234567890abcdef"
    finding = evaluate_security([row(None, message=message, status=None)], NOW).firing[LOG_ALERT_TYPE]
    assert "abcdef1234567890abcdef" not in str(finding.evidence)


# ---- package updates

GOOD = {"upgradable": 12, "security": 4, "reboot_required": True, "packages": ["openssl", "libc6"], "os": "Ubuntu 22.04.4 LTS"}


def test_a_well_formed_report_is_kept_and_security_updates_open_an_incident():
    record = clean_updates(GOOD)
    assert record == GOOD
    finding = evaluate_updates(record).firing[INCIDENT_TYPE]
    assert finding.severity == "warning" and "4 security updates waiting (12 packages" in finding.title and "restart" in finding.title


def test_ten_or_more_security_updates_are_critical_and_none_closes_it():
    assert evaluate_updates({**GOOD, "security": 10}).firing[INCIDENT_TYPE].severity == "critical"
    out = evaluate_updates({**GOOD, "security": 0})
    assert out.firing == {} and out.clear == {INCIDENT_TYPE}
    one = evaluate_updates({**GOOD, "security": 1, "reboot_required": False}).firing[INCIDENT_TYPE]
    assert "1 security update waiting" in one.title and "restart" not in one.title


@pytest.mark.parametrize(
    "bad",
    [None, "x", [], {}, {**GOOD, "upgradable": -1}, {**GOOD, "security": 99}, {**GOOD, "reboot_required": "yes"}, {**GOOD, "packages": ["Bad Name"]}, {**GOOD, "packages": ["a"] * 11}, {**GOOD, "os": 5}, {**GOOD, "upgradable": True}],
)
def test_anything_not_exactly_right_stores_nothing(bad):
    db = FakeDB()
    assert store_updates(db, TENANT, SITE, bad) is None and db.rows("site_updates") == []


def test_the_newest_report_replaces_the_old_one_and_the_site_comes_from_the_token():
    db = FakeDB()
    store_updates(db, TENANT, SITE, GOOD, NOW)
    store_updates(db, TENANT, SITE, {**GOOD, "security": 0}, NOW)
    [stored] = db.rows("site_updates")
    assert stored["security"] == 0 and stored["site_id"] == str(SITE) and stored["tenant_id"] == str(TENANT)


def test_the_migration_has_the_types_and_the_table_with_row_level_security():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0040_security_and_updates.sql").read_text(encoding="utf-8")
    for needle in ("'security_probe'", "'log_alert'", "'outdated_packages'", "create table public.site_updates", "enable row level security", "private.user_tenant_ids()"):
        assert needle in sql


# ---- the tool the agent uses

def test_the_security_tool_gives_open_findings_and_the_last_package_report_and_says_what_it_does_not_check():
    from app.tools.registry import run_tool

    from tests.test_tools import SITE as T_SITE, TENANT as T_TENANT, add_incident
    from tests.test_tools import NOW as T_NOW, ToolContext

    db = FakeDB()
    db.rows("sites").append({"id": str(T_SITE), "tenant_id": str(T_TENANT), "name": "Acme", "status": "active", "settings": {}})
    add_incident(db, "security_probe", site=T_SITE, tenant=T_TENANT, title="Someone is probing the site")
    add_incident(db, "site_down", site=T_SITE, tenant=T_TENANT)  # not a security finding
    store_updates(db, T_TENANT, T_SITE, GOOD, T_NOW - timedelta(hours=3))
    result = run_tool(ToolContext(db=db, tenant_id=T_TENANT, site_id=T_SITE, now=T_NOW), "get_security", {})
    assert result.ok
    assert [f["type"] for f in result.data["open_findings"]] == ["security_probe"]
    assert result.data["updates"]["security_updates"] == 4 and result.data["updates"]["restart_needed"] is True and result.data["updates"]["reported_hours_ago"] == 3.0
    assert "OSV" in result.data["not_checked"] and result.data["libraries"] is None

    empty = FakeDB()
    empty.rows("sites").append({"id": str(T_SITE), "tenant_id": str(T_TENANT), "name": "Acme", "status": "active", "settings": {}})
    nothing = run_tool(ToolContext(db=empty, tenant_id=T_TENANT, site_id=T_SITE, now=T_NOW), "get_security", {})
    assert nothing.data["updates"] is None and "No package report" in nothing.data["updates_note"]


def test_a_whatsapp_alert_carries_the_tip_for_its_kind_of_incident():
    from app.whatsapp.notify import alert_text

    text = alert_text("Acme", "4 security updates waiting", "warning", "Install the updates.")
    assert "Tip: Install the updates." in text and text.startswith("ALERT (warning) on Acme")
    assert "Tip:" not in alert_text("Acme", "x", "warning")


# ---- attacks tagged by the collector (every request is checked, whatever the site answered)

def tagged(kind, path="/search", status=200, extra="", times=1):
    count = f" (x{times})" if times > 1 else ""
    return row(path, status=status, message=f"GET {path} returned {status} [attack: {kind}]{extra}{count}")


@pytest.mark.parametrize("kind,name", [("xss", "XSS"), ("sql_injection", "SQL injection"), ("path_traversal", "path traversal"), ("command_injection", "command injection")])
def test_a_tagged_injection_answered_200_is_critical_and_named(kind, name):
    finding = evaluate_security([tagged(kind, extra=" q=<script>alert(1)</script>")], NOW).firing[PROBE_TYPE]
    assert finding.severity == "critical" and name in finding.title and finding.evidence["kinds"] == {kind: 1}
    assert finding.evidence["examples"][0].startswith("/search ")


def test_repeated_lines_count_for_every_request_they_stand_for():
    finding = evaluate_security([tagged("xss", times=750), tagged("sql_injection", times=20)], NOW).firing[PROBE_TYPE]
    assert finding.evidence["kinds"] == {"xss": 750, "sql_injection": 20} and finding.evidence["attack_requests"] == 770
    assert "cross-site scripting (XSS) (750), SQL injection (20)" in finding.title
    # Failed logins in a few collapsed lines reach the limit too.
    logins = [row("/login", status=401, message=f"POST /login returned 401 (x{LOGIN_FAILURES // 2})") for _ in range(2)]
    assert evaluate_security(logins, NOW).firing[PROBE_TYPE].evidence["failed_logins"] == LOGIN_FAILURES


def test_password_guessing_is_critical_and_a_scanner_is_a_warning():
    brute = row("/login", status=None, message="POST /login: 40 sign-in attempts in one check, 40 refused [attack: brute_force]")
    finding = evaluate_security([brute], NOW).firing[PROBE_TYPE]
    assert finding.severity == "critical" and "password guessing" in finding.title
    scan = row(None, status=None, message="60 different missing pages asked for in one check, for example /a, /b [attack: scanner]")
    finding = evaluate_security([scan, tagged("scanner", path="/", extra=" (tool: sqlmap)")], NOW).firing[PROBE_TYPE]
    assert finding.severity == "warning" and "vulnerability scanner" in finding.title and finding.evidence["kinds"] == {"scanner": 2}
