import json
import logging
from datetime import datetime, timezone

import httpx
import pytest
from collector.actions import (
    ActionFailed,
    ContainerInfo,
    DockerApi,
    DockerCli,
    Pm2,
    Pm2Process,
    parse_inspect,
)
from collector.config import Settings
from collector.metrics import SystemMetrics
from collector.sender import build_payload
from collector.services import (
    MAX_SERVICES,
    ServiceReader,
    ServiceStatus,
    container_state,
    pm2_state,
    uptime_since,
)
from collector.site_check import SiteCheck

NOW = datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc)


def info(name="web", *, running=True, restarting=False, health=None, started="2026-11-05T11:00:00.123456789Z", restarts=0):
    return ContainerInfo(labels={"watchdog.monitor": "true"}, running=running, restarting=restarting, health=health, name=name, started_at=started, restart_count=restarts)


class FakeDocker:
    def __init__(self, infos: dict[str, ContainerInfo | None], listed=None, error: Exception | None = None):
        self.infos, self.listed, self.error = infos, listed if listed is not None else list(infos), error

    def list_monitored(self):
        if self.error:
            raise self.error
        return self.listed

    def inspect(self, name):
        return self.infos.get(name)

    def restart(self, name):
        raise AssertionError("reading must never restart anything")


class FakePm2:
    def __init__(self, processes=None, error: Exception | None = None):
        self.processes_, self.error = processes or {}, error

    def processes(self):
        if self.error:
            raise self.error
        return self.processes_


def reader(docker=None, pm2=None, monitored=(), **kw):
    return ServiceReader(docker or FakeDocker({}), pm2 or FakePm2(), monitored, **kw)


# ---- states

def test_a_container_is_running_restarting_or_stopped():
    assert container_state(info()) == "running"
    assert container_state(info(running=False)) == "stopped"
    assert container_state(info(running=True, restarting=True)) == "restarting"
    assert container_state(info(running=False, restarting=True)) == "restarting"


@pytest.mark.parametrize("status, state", [("online", "running"), ("launching", "restarting"), ("waiting restart", "restarting"), ("stopped", "stopped"),
                                            ("errored", "stopped"), ("stopping", "stopped"), ("one-launch-status", "stopped"), ("unknown", "stopped")])
def test_pm2_statuses_become_the_same_three_states(status, state):
    assert pm2_state(status) == state


def test_uptime_is_read_from_the_way_docker_writes_a_time():
    assert uptime_since("2026-11-05T11:00:00.123456789Z", NOW) == 3599
    assert uptime_since("2026-11-05T11:59:00Z", NOW) == 60
    assert uptime_since("2026-11-05T12:00:30Z", NOW) == 0  # a clock slightly ahead is never negative
    assert uptime_since("2026-11-05T11:00:00+00:00", NOW) == 3600
    for odd in (None, "", "0001-01-01T00:00:00Z", "not a time", "2026-13-45"):
        assert uptime_since(odd, NOW) is None


# ---- what is reported

def test_a_running_container_is_reported_with_its_uptime_and_restarts():
    docker = FakeDocker({"web": info(health="healthy", restarts=2)})
    [service] = reader(docker).read(NOW)
    assert service == ServiceStatus("web", "container", "running", "healthy", 3599, 2)


def test_a_stopped_container_has_no_uptime_and_a_restart_loop_is_visible():
    docker = FakeDocker({"web": info(running=False), "db": info("db", restarting=True, restarts=14)})
    by_name = {s.name: s for s in reader(docker).read(NOW)}
    assert (by_name["web"].state, by_name["web"].uptime_seconds) == ("stopped", None)
    assert (by_name["db"].state, by_name["db"].restarts, by_name["db"].uptime_seconds) == ("restarting", 14, None)


def test_only_known_health_words_are_sent():
    docker = FakeDocker({"a": info("a", health="starting"), "b": info("b", health="surprise"), "c": info("c", health="unhealthy")})
    assert {s.name: s.health for s in reader(docker).read(NOW)} == {"a": "starting", "b": None, "c": "unhealthy"}


def test_names_the_dashboard_cannot_store_and_vanished_containers_are_skipped_not_guessed():
    docker = FakeDocker({"good": info("good"), "gone": None}, listed=["good", "gone", "bad name", "-rf", "../x", "x" * 80])
    assert [s.name for s in reader(docker).read(NOW)] == ["good"]


def test_at_most_fifty_are_reported():
    many = {f"c{i}": info(f"c{i}") for i in range(80)}
    assert len(reader(FakeDocker(many)).read(NOW)) == MAX_SERVICES


def test_pm2_processes_are_reported_only_if_named():
    started = (NOW.timestamp() - 7200) * 1000
    pm2 = FakePm2({"api": Pm2Process("online", started, 3), "secret-job": Pm2Process("online", started, 0)})
    services = ServiceReader(FakeDocker({}), pm2, ["api"], docker=False).read(NOW)
    assert services == [ServiceStatus("api", "pm2", "running", None, 7200, 3)]


def test_a_named_pm2_process_that_pm2_does_not_know_is_reported_stopped():
    [service] = ServiceReader(FakeDocker({}), FakePm2({}), ["api"], docker=False).read(NOW)
    assert (service.name, service.state, service.uptime_seconds, service.restarts) == ("api", "stopped", None, 0)


def test_pm2_launching_is_restarting_and_a_stopped_one_has_no_uptime():
    pm2 = FakePm2({"a": Pm2Process("launching", None, 1), "b": Pm2Process("errored", 1000.0, 9)})
    states = {s.name: (s.state, s.uptime_seconds) for s in ServiceReader(FakeDocker({}), pm2, ["a", "b"], docker=False).read(NOW)}
    assert states == {"a": ("restarting", None), "b": ("stopped", None)}


def test_containers_and_processes_are_reported_together():
    services = ServiceReader(FakeDocker({"web": info()}), FakePm2({"api": Pm2Process("online", None, 0)}), ["api"]).read(NOW)
    assert [(s.name, s.kind) for s in services] == [("web", "container"), ("api", "pm2")]


def test_nothing_to_report_on_means_no_snapshot_not_an_empty_one():
    assert ServiceReader(FakeDocker({}), FakePm2(), [], docker=False).read(NOW) is None
    assert ServiceReader(FakeDocker({}), FakePm2(), [], docker=False).enabled is False
    assert reader(FakeDocker({})).read(NOW) == []  # Docker is read and simply has no labelled containers


# ---- when it cannot look

@pytest.mark.parametrize("error", [ActionFailed("Docker answered HTTP 500."), httpx.ConnectError("refused"), OSError("no socket"), RuntimeError("bug")])
def test_if_docker_cannot_be_read_nothing_is_sent_so_the_dashboard_keeps_what_it_knew(error):
    assert reader(FakeDocker({}, error=error)).read(NOW) is None


def test_if_pm2_cannot_be_read_the_containers_are_not_sent_alone():
    # A partial snapshot would make the API forget the processes. All or nothing.
    assert ServiceReader(FakeDocker({"web": info()}), FakePm2(error=ActionFailed("pm2 jlist failed")), ["api"]).read(NOW) is None


def test_the_problem_is_logged_once_and_the_recovery_is_logged(caplog):
    docker = FakeDocker({"web": info()}, error=ActionFailed("down"))
    r = reader(docker)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            r.read(NOW)
        assert sum("could not read" in m for m in caplog.messages) == 1
        docker.error = None
        assert r.read(NOW) is not None
        assert any("works again" in m for m in caplog.messages)


def test_a_failure_never_logs_details_that_could_hold_a_secret(caplog):
    with caplog.at_level(logging.WARNING):
        reader(FakeDocker({}, error=RuntimeError("password=hunter2 at /root/.docker"))).read(NOW)
    assert "hunter2" not in caplog.text and "/root" not in caplog.text


def test_reading_never_restarts_anything():
    reader(FakeDocker({"web": info()})).read(NOW)  # FakeDocker.restart raises if it is ever called


# ---- the request body

METRICS = SystemMetrics(cpu_percent=1, cpu_steal_percent=None, cpu_iowait_percent=None, ram_percent=2, disk_percent=3)
CHECK = SiteCheck(is_up=True, http_status=200, response_time_ms=100)


def test_the_services_go_in_the_body_only_when_they_were_read():
    without = build_payload(NOW, METRICS, CHECK)
    assert "services" not in without
    assert build_payload(NOW, METRICS, CHECK, None) == without
    body = build_payload(NOW, METRICS, CHECK, [ServiceStatus("web", "container", "running", "healthy", 60, 0)])
    assert body["services"] == [{"name": "web", "kind": "container", "state": "running", "health": "healthy", "uptime_seconds": 60, "restarts": 0, "image": None}]
    assert build_payload(NOW, METRICS, CHECK, [])["services"] == []  # looked, and there were none


# ---- reading Docker

def docker_api(handler):
    return DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)))


def test_the_http_api_lists_both_labels_without_duplicates():
    seen = []

    def handler(request: httpx.Request):
        filters = json.loads(request.url.params["filters"])
        seen.append((request.url.path, request.url.params["all"], filters))
        label = filters["label"][0]
        return httpx.Response(200, json=[{"Names": ["/web"]}, {"Names": ["/worker"]}] if "monitor" in label else [{"Names": ["/web"]}, {"Names": ["/db"]}])

    assert docker_api(handler).list_monitored() == ["web", "worker", "db"]
    assert seen == [("/containers/json", "1", {"label": ["watchdog.monitor=true"]}), ("/containers/json", "1", {"label": ["watchdog.allow=true"]})]


def test_the_http_api_list_errors_are_failures():
    with pytest.raises(ActionFailed, match="HTTP 500"):
        docker_api(lambda r: httpx.Response(500)).list_monitored()


def test_the_docker_program_lists_with_a_fixed_argument_list():
    calls = []

    def runner(args, timeout):
        calls.append(args)
        return 0, "web\nworker\n\n" if "monitor" in args[4] else "web\ndb\n"

    assert DockerCli(runner).list_monitored() == ["web", "worker", "db"]
    assert calls[0] == ["docker", "ps", "-a", "--filter", "label=watchdog.monitor=true", "--format", "{{.Names}}"]
    with pytest.raises(ActionFailed, match="docker ps failed"):
        DockerCli(lambda a, t: (1, "permission denied")).list_monitored()


def test_inspect_gives_the_name_start_time_and_restart_count():
    data = {"Name": "/web", "RestartCount": 4, "Config": {"Labels": {}}, "State": {"Running": True, "StartedAt": "2026-11-05T11:00:00Z"}}
    parsed = parse_inspect([data])
    assert (parsed.name, parsed.restart_count, parsed.started_at) == ("web", 4, "2026-11-05T11:00:00Z")
    odd = parse_inspect({"Name": None, "RestartCount": "x", "Config": {}, "State": {"StartedAt": 5}})
    assert (odd.name, odd.restart_count, odd.started_at) == ("", 0, None)


def test_pm2_processes_carry_their_start_time_and_restarts():
    out = json.dumps([{"name": "api", "pm2_env": {"status": "online", "pm_uptime": 1_700_000_000_000, "restart_time": 3}}, {"name": "b", "pm2_env": {}}, {"pm2_env": {}}, "x"])
    processes = Pm2(lambda a, t: (0, out)).processes()
    assert (processes["api"].status, processes["api"].started_ms, processes["api"].restarts) == ("online", 1_700_000_000_000, 3)
    assert processes["b"].status == "unknown" and processes["b"].started_ms is None and set(processes) == {"api", "b"}


# ---- settings

def settings(**kw):
    return Settings(collector_token="t", site_url="http://site.example", _env_file=None, **kw)


def test_reporting_defaults_and_the_pm2_names_are_the_union_of_both_lists():
    s = settings()
    assert s.services_docker is True and s.pm2_monitored == frozenset()
    assert settings(pm2_allowlist="a,b", pm2_monitor="b, c").pm2_monitored == frozenset({"a", "b", "c"})
    assert settings(pm2_allowlist="a", pm2_monitor="c").pm2_names == frozenset({"a"})  # monitoring never widens what actions may touch


def test_a_bad_pm2_monitor_name_is_refused_at_start():
    with pytest.raises(Exception):
        settings(pm2_monitor="ok,bad name")
