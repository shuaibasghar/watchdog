"""The live reads the collector answers: named, read only, secrets hidden, plain answers when something is missing."""

import io
import json
import tarfile
from datetime import datetime, timezone

import httpx
import pytest

from collector import livepoller, probes

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def frame(text: str, stream: int = 1) -> bytes:
    data = text.encode()
    return bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


def tar_of(name: str, text: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        data = text.encode()
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


CONTAINERS = [
    {"Names": ["/api"], "Image": "acme/api:1", "State": "running", "Status": "Up 2 hours", "Ports": [{"PrivatePort": 8000, "PublicPort": 8000, "Type": "tcp"}],
     "Labels": {"com.docker.compose.project": "acme", "com.docker.compose.service": "api", "watchdog.allow": "true"}, "Created": NOW.timestamp() - 86400},
    {"Names": ["/caddy"], "Image": "caddy:2", "State": "running", "Status": "Up 2 hours", "Ports": [], "Labels": {"com.docker.compose.project": "acme"}},
    {"Names": ["/worker"], "Image": "acme/worker", "State": "exited", "Status": "Exited (137) 5 minutes ago", "Ports": [], "Labels": {}},
]
INSPECT = {
    "Name": "/worker", "Path": "python", "Args": ["worker.py", "--password=hunter2secret"], "RestartCount": 4,
    "State": {"Status": "exited", "Running": False, "OOMKilled": True, "ExitCode": 137, "StartedAt": "2026-12-03T11:00:00.123456789Z", "FinishedAt": "2026-12-03T11:55:00Z",
              "Health": {"Status": "unhealthy", "FailingStreak": 3, "Log": [{"ExitCode": 1, "Output": "curl: connection refused"}]}},
    "Config": {"Image": "acme/worker", "Env": ["DATABASE_URL=postgres://u:supersecret@db/x", "API_KEY=abc", "PATH=/usr/bin"], "Labels": {}, "WorkingDir": "/app"},
    "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "Memory": 268435456, "NanoCpus": 500000000},
    "Mounts": [{"Type": "volume", "Name": "data", "Destination": "/data", "RW": True}], "NetworkSettings": {"Networks": {"acme_default": {}}},
    "Created": "2026-12-01T12:00:00Z",
}


def docker_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/containers/json":
        return httpx.Response(200, json=CONTAINERS)
    if path == "/containers/worker/json":
        return httpx.Response(200, json=INSPECT)
    if path.endswith("/json") and path.startswith("/containers/"):
        return httpx.Response(404, json={"message": "no such container"})
    if path == "/containers/api/logs":
        body = b"".join(frame(f"2026-12-03T11:{m:02d}:00Z line {m} {'ERROR boom ' if m % 10 == 0 else ''}token=abcdefghijklmnop1234567890\n") for m in range(60))
        return httpx.Response(200, content=body)
    if path.endswith("/stats"):
        return httpx.Response(200, json={
            "cpu_stats": {"cpu_usage": {"total_usage": 2_000_000}, "system_cpu_usage": 20_000_000, "online_cpus": 2},
            "precpu_stats": {"cpu_usage": {"total_usage": 1_000_000}, "system_cpu_usage": 10_000_000},
            "memory_stats": {"usage": 200 * 1048576, "limit": 1000 * 1048576, "stats": {"inactive_file": 50 * 1048576}},
            "networks": {"eth0": {"rx_bytes": 1048576, "tx_bytes": 2097152}}, "pids_stats": {"current": 7}})
    if path == "/containers/caddy/archive":
        if request.url.params.get("path") == "/etc/caddy/Caddyfile":
            return httpx.Response(200, content=tar_of("Caddyfile", "acme.example {\n  reverse_proxy api:8000\n  basicauth { admin password=s3cretvalue123 }\n}\n"))
        return httpx.Response(404)
    if path == "/system/df":
        return httpx.Response(200, json={"Images": [{"RepoTags": ["acme/api:1"], "Size": 300 * 1048576, "Containers": 1, "Created": NOW.timestamp()},
                                                    {"RepoTags": None, "Size": 100 * 1048576, "Containers": 0}],
                                         "Containers": [{"Names": ["/api"], "SizeRw": 1048576, "Mounts": [{"Name": "data"}]}],
                                         "Volumes": [{"Name": "data", "Driver": "local", "UsageData": {"Size": 5 * 1048576, "RefCount": 1}, "Labels": {}}],
                                         "BuildCache": [{"Size": 10 * 1048576, "InUse": False}]})
    if path == "/events":
        lines = [{"Action": "die", "time": int(NOW.timestamp()) - 300, "Actor": {"Attributes": {"name": "worker", "exitCode": "137"}}},
                 {"Action": "oom", "time": int(NOW.timestamp()) - 301, "Actor": {"Attributes": {"name": "worker"}}}]
        return httpx.Response(200, text="\n".join(json.dumps(l) for l in lines))
    return httpx.Response(404)


def host(run=None, roots=(), docker=True):
    client = httpx.Client(base_url="http://docker", transport=httpx.MockTransport(docker_handler)) if docker else None
    return probes.Host(docker=client, run=run, roots=lambda: list(roots), site_url="https://acme.example", now=lambda: NOW, exists=lambda p: False)


def ask(probe, args=None, **kw):
    return probes.answer({"probe": probe, "args": args or {}}, host(**kw))


# ---- Docker

def test_every_container_is_listed_with_its_state_ports_and_compose_service():
    out = ask("docker_containers")
    assert out["ok"] and out["data"]["total"] == 3 and out["data"]["running"] == 2
    api = out["data"]["containers"][0]
    assert api["ports"] == ["8000->8000/tcp"] and api["compose_service"] == "api" and api["restart_allowed"] is True


def test_inspect_shows_why_it_stopped_and_env_names_but_never_values():
    data = ask("docker_inspect", {"name": "worker"})["data"]
    assert data["state"]["oom_killed"] is True and data["state"]["exit_code"] == 137 and data["restart_count"] == 4
    assert data["env_names"] == ["API_KEY", "DATABASE_URL", "PATH"]
    text = json.dumps(data)
    assert "supersecret" not in text and "hunter2secret" not in text and "abc" not in data["env_names"]
    assert data["health"]["status"] == "unhealthy" and data["limits"] == {"memory_mb": 256.0, "cpus": 0.5}
    assert data["state"]["started_minutes_ago"] == 60


def test_an_unknown_container_gets_a_plain_answer_with_the_names_there_are():
    out = ask("docker_inspect", {"name": "ghost"})
    assert out == {"ok": False, "error": "there is no container named ghost. The containers are: api, caddy, worker"}


def test_a_short_or_compose_name_finds_the_one_container():
    assert probes.resolve_container(host(), "API") == "api"
    assert probes.resolve_container(host(), "work") == "worker"
    data = ask("docker_logs", {"name": "ap", "lines": 2})["data"]
    assert data["container"] == "api" and data["asked_for"] == "ap" and len(data["lines"]) == 2


def test_several_matches_are_named_so_the_owner_can_pick():
    out = ask("docker_inspect", {"name": "a"})  # api and caddy both contain "a", and both run
    assert not out["ok"] and "several containers match a: api, caddy" in out["error"]


def test_a_quiet_container_shows_its_last_lines_instead_of_nothing():
    def handler(request):
        if request.url.path == "/containers/json":
            return httpx.Response(200, json=CONTAINERS)
        if "since" in request.url.params:
            return httpx.Response(200, content=b"")
        return httpx.Response(200, content=frame("2026-12-01T09:00:00Z started on port 8000\n"))

    h = probes.Host(docker=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)), now=lambda: NOW)
    data = probes.answer({"probe": "docker_logs", "args": {"name": "api"}}, h)["data"]
    assert data["lines"] == ["2026-12-01T09:00:00Z started on port 8000"] and "Nothing was printed in the last 60 minutes" in data["note"]


@pytest.mark.parametrize("name", ["", "a;rm -rf /", "-v", "../etc", "a b", 5])
def test_names_that_are_not_plain_are_refused(name):
    out = ask("docker_logs", {"name": name})
    assert not out["ok"]


def test_logs_are_filtered_cut_and_cleaned_of_secrets():
    data = ask("docker_logs", {"name": "api", "errors_only": True, "lines": 3})["data"]
    assert data["lines_matching"] == 6 and len(data["lines"]) == 3 and all("ERROR boom" in l for l in data["lines"])
    assert "abcdefghijklmnop1234567890" not in json.dumps(data)
    found = ask("docker_logs", {"name": "api", "contains": "line 7 "})["data"]
    assert found["lines_matching"] == 1


def test_stats_give_cpu_of_one_core_memory_without_cache_and_network():
    [row] = ask("docker_stats", {"name": "api"})["data"]["containers"]
    assert row["cpu_percent"] == 20.0 and row["memory_mb"] == 150.0 and row["memory_percent"] == 15.0
    assert row["net_received_mb"] == 1.0 and row["processes"] == 7


def test_disk_volumes_images_and_events():
    disk = ask("docker_disk")["data"]
    assert disk["images"]["unused"] == 1 and disk["images"]["unused_mb"] == 100.0 and disk["build_cache"]["reclaimable_mb"] == 10.0
    assert ask("docker_volumes")["data"]["volumes"][0] == {"name": "data", "driver": "local", "size_mb": 5.0, "used_by": ["api"], "project": None}
    assert ask("docker_images")["data"]["images"][1]["tags"] == ["<none> (dangling)"]
    events = ask("docker_events", {"minutes": 60})["data"]
    assert events["count"] == 2 and events["events"][1]["exit_code"] == "137"


def test_the_web_server_config_is_read_from_its_container_with_secrets_hidden():
    data = ask("webserver_config")["data"]
    [conf] = data["files"]
    assert conf["where"] == "container caddy" and "reverse_proxy api:8000" in conf["text"] and "s3cretvalue123" not in conf["text"]


def test_without_docker_the_answer_says_why():
    out = ask("docker_containers", docker=False)
    assert not out["ok"] and "docker group" in out["error"]


def test_compose_projects_group_the_services():
    [project] = ask("compose_projects")["data"]["projects"]
    assert project["name"] == "acme" and {s["container"] for s in project["services"]} == {"api", "caddy"}


# ---- programs

def runner(outputs):
    calls = []

    def run(args, timeout):
        calls.append(args)
        for key, value in outputs.items():
            if args[: len(key)] == list(key):
                return value
        return 127, f"{args[0]} is not installed or not on the PATH"

    run.calls = calls
    return run


def test_systemd_services_show_the_failed_ones():
    run = runner({("systemctl", "list-units"): (0, "caddy.service loaded active running Caddy\nbackup.service loaded failed failed Nightly backup\n")})
    data = ask("systemd_services", {"state": "all"}, run=run)["data"]
    assert data["failed"] == ["backup.service"] and data["count"] == 2


def test_pm2_list_and_logs(tmp_path):
    log = tmp_path / "err.log"
    log.write_text("ok\nError: cannot connect password=topsecret99\nok again\n")
    jlist = json.dumps([{"name": "web", "pm_id": 0, "monit": {"cpu": 3, "memory": 52428800},
                         "pm2_env": {"status": "online", "restart_time": 2, "pm_uptime": NOW.timestamp() * 1000 - 600000, "pm_err_log_path": str(log), "exec_mode": "fork_mode"}}])
    run = runner({("pm2", "jlist"): (0, jlist)})
    [proc] = ask("pm2_list", run=run)["data"]["processes"]
    assert proc["memory_mb"] == 50.0 and proc["uptime_minutes"] == 10 and proc["restarts"] == 2
    logs = ask("pm2_logs", {"name": "web", "errors_only": True}, run=run)["data"]
    assert logs["lines_matching"] == 1 and "topsecret99" not in logs["lines"][0]
    assert ask("pm2_logs", {"name": "nope"}, run=run) == {"ok": False, "error": "PM2 has no process named nope"}


def test_a_missing_program_is_said_plainly():
    out = ask("pm2_list", run=runner({}))
    assert out == {"ok": False, "error": "pm2 is not installed on this server"}


def test_programs_get_fixed_arguments_and_never_a_shell():
    run = runner({("journalctl",): (0, "2026-12-03 caddy: error x\n")})
    ask("system_logs", {"unit": "caddy", "minutes": 30, "level": "err"}, run=run)
    assert run.calls == [["journalctl", "--no-pager", "-o", "short-iso", "-p", "err", "--since=-30min", "-n", "80", "-u", "caddy"]]
    assert not ask("service_status", {"name": "caddy; reboot"}, run=run)["ok"]


def test_ports_say_who_can_reach_them():
    run = runner({("ss",): (0, "tcp LISTEN 0 4096 0.0.0.0:443 0.0.0.0:*\ntcp LISTEN 0 4096 127.0.0.1:5432 0.0.0.0:*\n")})
    ports = ask("listening_ports", run=run)["data"]["ports"]
    assert {p["port"]: p["reachable_from"] for p in ports} == {443: "open to the internet (unless a firewall blocks it)", 5432: "this server only"}


def test_disk_usage_only_measures_known_folders():
    assert not ask("disk_usage", {"folder": "/etc"}, run=runner({}))["ok"]


def test_app_manifests_read_package_json(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"name": "shop", "dependencies": {"next": "14.0.0"}, "scripts": {"start": "next start"}}))
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "package.json").write_text("{}")
    [m] = ask("app_manifests", roots=[str(tmp_path)])["data"]["manifests"]
    assert m["file"] == "package.json" and m["dependencies"] == {"next": "14.0.0"}


def test_an_unknown_probe_says_to_update():
    assert "update the collector" in ask("format_disk")["error"]


@pytest.mark.parametrize("path", ["no-slash", "http://evil.example/", "/a b", "/x\n"])
def test_http_check_refuses_a_path_that_is_not_a_plain_path_on_the_site(path):
    assert not ask("http_check", {"path": path})["ok"]


def test_a_huge_answer_is_cut_to_size():
    big = {"rows": [{"text": "x" * 500} for _ in range(400)]}
    assert len(json.dumps(probes._shrink(big, probes.MAX_ANSWER_CHARS))) <= probes.MAX_ANSWER_CHARS


# ---- the poller

class FakeApi:
    def __init__(self, items):
        self.items, self.reports = list(items), []

    def next(self):
        return self.items.pop(0) if self.items else None

    def report(self, rid, result):
        self.reports.append((rid, result))
        return True


def test_the_poller_answers_each_waiting_request():
    api = FakeApi([{"id": "1", "probe": "docker_containers", "args": {}}, {"id": "2", "probe": "nope", "args": {}}])
    h = host()
    while livepoller.handle_one(api, h):
        pass
    assert [r[0] for r in api.reports] == ["1", "2"] and api.reports[0][1]["ok"] and not api.reports[1][1]["ok"]
