"""The alert settings: validated, stored on the account, and really used by the rule engine and the approval window."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app import alert_settings as module
from app import ingest as ingest_module
from app.alert_settings import DEFAULTS, AlertSettingsIn, approval_window_for, load, thresholds_for
from app.commands_core import create_command
from app.deps import CurrentSite, CurrentUser, get_current_site, get_current_user
from app.main import app
from app.policy.check import ActionRequest
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER, SITE, OTHER_SITE = (uuid.uuid4() for _ in range(5))
GOOD = {
    "approval_timeout_minutes": 30, "cpu_percent": 80, "ram_percent": 85, "disk_percent": 70, "slow_response_ms": 800,
    "quiet_hours": {"enabled": True, "from": "23:00", "to": "06:30"},
}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.rows("tenants").append({"id": str(TENANT), "name": "Acme", "alert_settings": None})
    fake.rows("tenants").append({"id": str(OTHER_TENANT), "name": "Other", "alert_settings": None})
    fake.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Shop", "status": "active", "settings": {"actions_enabled": True, "containers": ["web"], "runtime": "docker"}})
    fake.rows("sites").append({"id": str(OTHER_SITE), "tenant_id": str(OTHER_TENANT), "name": "Theirs", "status": "active", "settings": {}})
    monkeypatch.setattr(module, "get_supabase", lambda: fake)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


def tenant(db, which=TENANT):
    return next(t for t in db.rows("tenants") if t["id"] == str(which))


# ---- reading

def test_an_account_that_never_changed_anything_has_the_defaults(db):
    r = TestClient(app).get("/settings/alerts")
    assert r.status_code == 200 and r.json() == DEFAULTS
    assert DEFAULTS["cpu_percent"] == 90 and DEFAULTS["approval_timeout_minutes"] == 15 and DEFAULTS["slow_response_ms"] == 1500


def test_what_is_stored_is_read_back_with_the_defaults_filling_the_gaps(db):
    tenant(db)["alert_settings"] = {"cpu_percent": 75}
    s = load(db, TENANT)
    assert s["cpu_percent"] == 75 and s["ram_percent"] == 90 and s["quiet_hours"] == DEFAULTS["quiet_hours"]


@pytest.mark.parametrize(
    "stored",
    [None, "x", 5, [], {}, {"cpu_percent": "high"}, {"cpu_percent": 5}, {"cpu_percent": 101}, {"cpu_percent": True}, {"cpu_percent": 80.5}, {"approval_timeout_minutes": 0},
     {"approval_timeout_minutes": 9999}, {"slow_response_ms": 10}, {"quiet_hours": "always"}, {"quiet_hours": {"enabled": True, "from": "25:00", "to": "07:00"}},
     {"quiet_hours": {"enabled": True, "from": "07:00", "to": "07:00"}}, {"quiet_hours": {"enabled": "yes", "from": "22:00", "to": "07:00"}}],
)
def test_a_stored_value_that_is_not_valid_is_ignored_and_the_default_is_used_never_an_error(db, stored):
    tenant(db)["alert_settings"] = stored
    assert load(db, TENANT) == DEFAULTS
    assert thresholds_for(db, TENANT).cpu_percent == 90


def test_one_bad_key_does_not_throw_away_the_good_ones(db):
    tenant(db)["alert_settings"] = {**GOOD, "cpu_percent": 5}
    s = load(db, TENANT)
    assert s["cpu_percent"] == 90 and s["ram_percent"] == 85 and s["slow_response_ms"] == 800 and s["quiet_hours"]["from"] == "23:00"


def test_an_unknown_account_and_a_broken_database_give_the_defaults(db, monkeypatch):
    assert load(db, uuid.uuid4()) == DEFAULTS

    class Broken:
        def table(self, *a):
            raise RuntimeError("down")

    assert load(Broken(), TENANT) == DEFAULTS


# ---- writing

def test_the_owner_can_change_them_and_they_are_stored_on_the_account(db):
    r = TestClient(app).put("/settings/alerts", json=GOOD)
    assert r.status_code == 200 and r.json() == GOOD
    assert tenant(db)["alert_settings"]["cpu_percent"] == 80 and tenant(db, OTHER_TENANT)["alert_settings"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"approval_timeout_minutes": 0}, {"approval_timeout_minutes": 121}, {"approval_timeout_minutes": 1.5}, {"approval_timeout_minutes": "15"}, {"approval_timeout_minutes": True},
        {"cpu_percent": 49}, {"cpu_percent": 101}, {"ram_percent": 0}, {"disk_percent": -1}, {"cpu_percent": 90.5}, {"cpu_percent": None},
        {"slow_response_ms": 199}, {"slow_response_ms": 60_001}, {"slow_response_ms": "slow"},
        {"quiet_hours": {"enabled": True, "from": "22:00", "to": "22:00"}}, {"quiet_hours": {"enabled": True, "from": "7pm", "to": "07:00"}},
        {"quiet_hours": {"enabled": "yes", "from": "22:00", "to": "07:00"}}, {"quiet_hours": {"enabled": 1, "from": "22:00", "to": "07:00"}}, {"quiet_hours": {"enabled": True, "from": 2200, "to": "07:00"}},
        {"quiet_hours": {"enabled": True, "from": "22:00"}}, {"quiet_hours": {"enabled": True, "from": "22:00", "to": "07:00", "extra": 1}}, {"quiet_hours": None},
        {"api_key": "x"}, {"cpu_threshold": 80},
    ],
)
def test_a_value_out_of_range_the_wrong_type_or_an_unknown_key_is_refused_and_nothing_is_stored(db, change):
    r = TestClient(app).put("/settings/alerts", json={**GOOD, **change})
    assert r.status_code == 422 and tenant(db)["alert_settings"] is None


def test_a_missing_key_is_refused_so_one_save_is_always_the_whole_picture(db):
    body = {k: v for k, v in GOOD.items() if k != "cpu_percent"}
    assert TestClient(app).put("/settings/alerts", json=body).status_code == 422


def test_quiet_hours_may_be_switched_off_with_equal_times_kept(db):
    body = {**GOOD, "quiet_hours": {"enabled": False, "from": "08:00", "to": "08:00"}}
    assert TestClient(app).put("/settings/alerts", json=body).status_code == 200


def test_the_change_goes_in_the_audit_log_of_each_site_of_the_account_and_no_other(db):
    TestClient(app).put("/settings/alerts", json=GOOD)
    entries = db.rows("audit_log")
    assert [(e["site_id"], e["event"], e["actor"]) for e in entries] == [(str(SITE), "alert_settings_changed", f"owner:{USER}")]
    assert entries[0]["details"]["cpu_percent"] == 80 and entries[0]["details"]["quiet_hours_enabled"] is True


def test_no_login_is_refused(db):
    app.dependency_overrides.clear()
    assert TestClient(app).get("/settings/alerts").status_code in (401, 403)
    assert TestClient(app).put("/settings/alerts", json=GOOD).status_code in (401, 403)


def test_one_account_cannot_read_or_change_the_settings_of_another(db):
    tenant(db, OTHER_TENANT)["alert_settings"] = {**GOOD, "cpu_percent": 55}
    assert TestClient(app).get("/settings/alerts").json()["cpu_percent"] == 90
    TestClient(app).put("/settings/alerts", json=GOOD)
    assert tenant(db, OTHER_TENANT)["alert_settings"]["cpu_percent"] == 55


# ---- they really change what the system does

def test_the_limits_become_the_limits_of_the_rule_engine_and_nothing_else_about_it_changes(db):
    tenant(db)["alert_settings"] = GOOD
    t = thresholds_for(db, TENANT)
    assert (t.cpu_percent, t.ram_percent, t.disk_percent, t.slow_ms) == (80, 85, 70, 800)
    from app.rules.thresholds import DEFAULT_THRESHOLDS

    assert t.down_after == DEFAULT_THRESHOLDS.down_after and t.clear_margin == DEFAULT_THRESHOLDS.clear_margin and t.sustained_window == DEFAULT_THRESHOLDS.sustained_window


def test_a_lower_cpu_limit_opens_an_incident_that_the_default_would_not(db, monkeypatch):
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    api = TestClient(app)

    def feed(minutes_ago_start):
        for i in range(6):
            when = (datetime.now(timezone.utc) - timedelta(seconds=30 * (6 - i) + minutes_ago_start)).isoformat()
            assert api.post("/ingest", json={"collected_at": when, "is_up": True, "cpu_percent": 84.0}).status_code == 200

    feed(0)
    assert [i for i in db.rows("incidents") if i["type"] == "high_cpu"] == []  # 84 % is under the default limit of 90
    tenant(db)["alert_settings"] = {**DEFAULTS, "cpu_percent": 80}
    feed(600)
    assert [i["type"] for i in db.rows("incidents")].count("high_cpu") == 1
    app.dependency_overrides.pop(get_current_site, None)


def test_a_request_waits_as_long_as_the_account_allows_and_other_accounts_keep_the_default(db):
    tenant(db)["alert_settings"] = {**DEFAULTS, "approval_timeout_minutes": 45}
    assert approval_window_for(db, TENANT) == timedelta(minutes=45) and approval_window_for(db, OTHER_TENANT) == timedelta(minutes=15)
    now = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
    command = create_command(db, TENANT, SITE, ActionRequest("restart_container", "web"), requested_by="owner", actor=f"owner:{USER}", reason="Button.", now=now)
    assert command["expires_at"] == (now + timedelta(minutes=45)).isoformat()


def test_the_agent_tells_the_owner_the_real_waiting_time(db):
    from app.agent.propose import ask_for_action
    from app.tools.base import ToolContext

    tenant(db)["alert_settings"] = {**DEFAULTS, "approval_timeout_minutes": 45}
    result = ask_for_action(ToolContext(db=db, tenant_id=TENANT, site_id=SITE, now=datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)), "restart_container", "web", reason="r", run_id=None, incident_id=None)
    assert result.expires_in_minutes == 45


def test_the_migration_adds_the_column():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0033_tenant_alert_settings.sql").read_text(encoding="utf-8")
    assert "add column alert_settings jsonb" in sql


def test_the_model_is_strict_about_every_number():
    AlertSettingsIn.model_validate(GOOD)
    with pytest.raises(Exception):
        AlertSettingsIn.model_validate({**GOOD, "cpu_percent": "80"})
