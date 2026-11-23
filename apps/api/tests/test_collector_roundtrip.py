"""The real collector code talking to the real API code, so the two cannot drift apart.

The API runs in-process on an in-memory database; the collector's CommandApi and Executor are the ones that
run on a server. Only Docker, PM2 and the site are replaced by fakes.
"""

import uuid
from collections import deque

import pytest
from app import commands_api
from app.deps import CurrentSite, CurrentUser, get_current_site, get_current_user
from app.main import app
from collector.actions import ContainerInfo, Executor, Pm2
from collector.commands import MONITOR_ONLY, CommandApi, handle_one
from collector.site_check import SiteCheck
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, USER, SITE, OTHER_SITE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class Docker:
    def __init__(self, labels):
        self.labels, self.restarted = labels, False

    def inspect(self, name):
        return ContainerInfo(self.labels, running=True, restarting=False, health=None)

    def restart(self, name):
        self.restarted = True


class NoPm2(Pm2):
    def __init__(self):
        pass

    def statuses(self):
        return {}


class Ticker:
    """A clock that moves only when the executor sleeps, so waiting for 5 seconds takes no time (and does end)."""

    now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def executor(docker, site_up=True):
    check = SiteCheck(is_up=site_up, http_status=200 if site_up else None, response_time_ms=150 if site_up else None)
    ticker = Ticker()
    return Executor(containers=docker, pm2=NoPm2(), pm2_allowlist=frozenset(), site_url="http://site.example", verify_sec=5,
                    site_check=lambda url: check, clock=ticker.clock, sleep=ticker.sleep)


@pytest.fixture
def world(monkeypatch):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active",
                             "settings": {"runtime": "docker", "actions_enabled": True, "containers": ["web"]}})
    monkeypatch.setattr(commands_api, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    client = TestClient(app)
    yield db, client
    app.dependency_overrides.clear()


def approved(client):
    created = client.post("/commands", json={"site_id": str(SITE), "action": "restart_container", "target": "web"}).json()
    assert client.post(f"/commands/{created['id']}/approve").status_code == 200
    return created["id"]


def collector_round(client, ex, allow=True):
    api = CommandApi("http://testserver", "unused-in-this-test", client=client)
    return handle_one(api, ex, allow, deque(maxlen=10))


def only_command(db):
    return db.rows("commands")[0]


def audit_events(db):
    return [e["event"] for e in db.rows("audit_log")]


def test_an_approved_restart_is_picked_up_run_verified_and_recorded(world):
    db, client = world
    docker = Docker({"watchdog.allow": "true"})
    approved(client)
    assert collector_round(client, executor(docker))
    assert docker.restarted
    row = only_command(db)
    assert row["status"] == "done" and "Restarted container web" in row["result"]["output"] and "HTTP 200" in row["result"]["output"]
    assert audit_events(db) == ["requested", "approved", "started", "succeeded"]


def test_a_site_that_is_still_down_after_the_restart_is_recorded_as_failed(world):
    db, client = world
    approved(client)
    collector_round(client, executor(Docker({"watchdog.allow": "true"}), site_up=False))
    row = only_command(db)
    assert row["status"] == "failed" and "still not answering" in row["error"]
    assert audit_events(db)[-1] == "failed"


def test_the_collectors_own_allowlist_overrules_the_api(world):
    db, client = world
    docker = Docker({})  # no watchdog.allow label on this container
    approved(client)
    collector_round(client, executor(docker))
    assert not docker.restarted
    assert only_command(db)["status"] == "failed" and "watchdog.allow=true" in only_command(db)["error"]


def test_a_collector_in_monitor_only_mode_reports_why_nothing_ran(world):
    db, client = world
    docker = Docker({"watchdog.allow": "true"})
    approved(client)
    collector_round(client, executor(docker), allow=False)
    assert not docker.restarted and only_command(db)["status"] == "failed" and only_command(db)["error"] == MONITOR_ONLY


def test_nothing_is_picked_up_before_approval_or_by_another_sites_collector(world):
    db, client = world
    client.post("/commands", json={"site_id": str(SITE), "action": "restart_container", "target": "web"})
    docker = Docker({"watchdog.allow": "true"})
    assert not collector_round(client, executor(docker)) and not docker.restarted

    command_id = only_command(db)["id"]
    client.post(f"/commands/{command_id}/approve")
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=OTHER_SITE, tenant_id=TENANT)
    assert not collector_round(client, executor(docker)) and not docker.restarted
    assert only_command(db)["status"] == "approved"


def test_a_command_is_run_once_even_if_the_collector_asks_again(world):
    db, client = world
    docker = Docker({"watchdog.allow": "true"})
    approved(client)
    assert collector_round(client, executor(docker))
    assert not collector_round(client, executor(docker))  # the API has nothing more to give
    assert only_command(db)["status"] == "done"


def test_what_the_collector_sends_about_its_services_is_exactly_what_the_api_accepts(monkeypatch):
    from datetime import datetime, timezone

    from app import ingest as ingest_module
    from collector.metrics import SystemMetrics
    from collector.sender import build_payload
    from collector.services import ServiceStatus

    db = FakeDB()
    monkeypatch.setattr(ingest_module, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_site] = lambda: CurrentSite(id=SITE, tenant_id=TENANT)
    try:
        services = [ServiceStatus("web", "container", "running", "healthy", 120, 1), ServiceStatus("api", "pm2", "stopped", None, None, 0)]
        payload = build_payload(
            datetime.now(timezone.utc), SystemMetrics(cpu_percent=1, cpu_steal_percent=None, cpu_iowait_percent=None, ram_percent=2, disk_percent=3),
            SiteCheck(is_up=True, http_status=200, response_time_ms=100), services,
        )
        assert TestClient(app).post("/ingest", json=payload).status_code == 200
        # Without the list (Docker could not be read) the request is accepted too, and nothing is forgotten.
        payload.pop("services")
        assert TestClient(app).post("/ingest", json={**payload, "collected_at": datetime.now(timezone.utc).isoformat()}).status_code == 200
    finally:
        app.dependency_overrides.clear()
    stored = {r["name"]: r for r in db.rows("site_services")}
    assert set(stored) == {"web", "api"} and stored["web"]["health"] == "healthy" and stored["api"]["state"] == "stopped" and stored["api"]["kind"] == "pm2"
