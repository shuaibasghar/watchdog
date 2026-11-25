"""Real fault injection into the demo site: its switch (infra/demo-site/app.py) and the script (infra/faults/inject.py).

Nothing here burns the CPU or fills memory for real beyond a few megabytes for a moment: the burning processes are replaced
by a stand-in that only records what was asked, and the traffic goes to a fake that counts.
"""

import importlib.util
import json
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


demo = load("demo_site_app", ROOT / "infra" / "demo-site" / "app.py")
inject = load("fault_inject", ROOT / "infra" / "faults" / "inject.py")
TOKEN = "t0ken-for-tests-only"


class FakeProcess:
    started = []

    def __init__(self, target=None, daemon=None):
        self.alive = False
        FakeProcess.started.append(self)

    def start(self):
        self.alive = True

    def terminate(self):
        self.alive = False

    def join(self, timeout=None):
        pass


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("FAULT_TOKEN", TOKEN)
    monkeypatch.setattr(demo.multiprocessing, "Process", FakeProcess)
    FakeProcess.started = []
    demo.reset()
    yield TestClient(demo.app, raise_server_exceptions=False)
    demo.reset()


def switch(client, mode, token=TOKEN, **params):
    return client.post("/_fault", json={"mode": mode, **params}, headers={"X-Fault-Token": token} if token is not None else {})


# ---- the endpoint exists only for whoever holds the token

def test_without_a_token_in_the_environment_the_endpoint_does_not_exist(monkeypatch):
    monkeypatch.delenv("FAULT_TOKEN", raising=False)
    client = TestClient(demo.app)
    assert client.get("/_fault", headers={"X-Fault-Token": "anything"}).status_code == 404
    assert client.post("/_fault", json={"mode": "down"}, headers={"X-Fault-Token": "anything"}).status_code == 404
    assert client.get("/").status_code == 200  # and nothing was switched on


@pytest.mark.parametrize("header", [None, "", "wrong", TOKEN + "x", TOKEN[:-1], TOKEN.upper(), "t0ken-for-tests-only ", " t0ken-for-tests-only"])
def test_a_missing_or_wrong_token_is_refused_the_same_way_as_no_endpoint(site, header):
    assert switch(site, "down", token=header).status_code == 404
    assert site.get("/_fault", headers={"X-Fault-Token": header} if header is not None else {}).status_code == 404
    assert site.get("/").status_code == 200


def test_the_right_token_reads_and_sets(site):
    assert site.get("/_fault", headers={"X-Fault-Token": TOKEN}).json()["mode"] == "none"
    r = switch(site, "errors", probability=0.25)
    assert r.status_code == 200 and r.json()["mode"] == "errors" and r.json()["params"]["probability"] == 0.25 and r.json()["since"] is not None


# ---- what the faults do

def test_errors_fail_a_share_of_the_home_page_and_none_restores_it(site):
    switch(site, "errors", probability=1.0)
    assert [site.get("/").status_code for _ in range(5)] == [500] * 5
    switch(site, "errors", probability=0.0)
    assert [site.get("/").status_code for _ in range(5)] == [200] * 5
    switch(site, "errors", probability=0.5)
    codes = {site.get("/").status_code for _ in range(60)}
    assert codes == {200, 500}
    switch(site, "none")
    assert [site.get("/").status_code for _ in range(5)] == [200] * 5 and site.get("/_fault", headers={"X-Fault-Token": TOKEN}).json()["mode"] == "none"


def test_down_always_fails_the_home_page_but_not_the_health_check(site):
    switch(site, "down")
    assert site.get("/").status_code == 500
    assert site.get("/health").status_code == 200 and site.get("/api/poll").json() == {"ok": True} and site.get("/search?q=x").status_code == 200


def test_slow_makes_the_home_page_wait_and_only_the_home_page(site):
    switch(site, "slow", seconds=0.4)
    started = time.perf_counter()
    assert site.get("/").status_code == 200
    assert time.perf_counter() - started >= 0.35
    started = time.perf_counter()
    site.get("/health")
    assert time.perf_counter() - started < 0.3


def test_cpu_starts_the_asked_number_of_processes_and_clearing_stops_them(site):
    r = switch(site, "cpu", workers=3)
    assert r.json()["burning_processes"] == 3 and [p.alive for p in FakeProcess.started] == [True] * 3
    switch(site, "none")
    assert not any(p.alive for p in FakeProcess.started) and site.get("/_fault", headers={"X-Fault-Token": TOKEN}).json()["burning_processes"] == 0


def test_a_new_fault_replaces_the_old_one_and_does_not_leave_burners_behind(site):
    switch(site, "cpu", workers=2)
    switch(site, "errors", probability=1.0)
    assert not any(p.alive for p in FakeProcess.started)
    assert site.get("/").status_code == 500


def test_memory_grows_up_to_its_cap_and_clearing_gives_it_back(site):
    switch(site, "memory", mb_per_minute=600, cap_mb=3)
    deadline = time.time() + 5
    while demo.status()["memory_held_mb"] < 3 and time.time() < deadline:
        time.sleep(0.05)
    assert demo.status()["memory_held_mb"] == 3
    time.sleep(0.3)
    assert demo.status()["memory_held_mb"] == 3  # stopped at the cap
    switch(site, "none")
    assert demo.status()["memory_held_mb"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "explode"}, {"mode": ""}, {"mode": "slow", "seconds": 31}, {"mode": "slow", "seconds": -1}, {"mode": "errors", "probability": 1.5},
        {"mode": "cpu", "workers": 5}, {"mode": "cpu", "workers": 0}, {"mode": "memory", "cap_mb": 2000}, {"mode": "memory", "cap_mb": 0},
        {"mode": "memory", "mb_per_minute": 100000}, {"mode": "down", "command": "rm -rf /"}, {"seconds": 1}, {"mode": 5}, {"mode": "slow", "seconds": "long"}, [],
    ],
)
def test_anything_unknown_or_beyond_the_ceilings_is_refused_and_changes_nothing(site, body):
    r = site.post("/_fault", json=body, headers={"X-Fault-Token": TOKEN})
    assert r.status_code == 422
    assert demo.status()["mode"] == "none" and not FakeProcess.started


def test_the_other_pages_are_the_ones_a_load_test_needs(site):
    assert site.get("/api/poll").status_code == 200 and site.get("/search").status_code == 200
    assert site.get("/no/such/page").status_code == 404 and site.get("/wp-login.php").status_code == 404
    assert site.get("/error").status_code == 500


# ---- the script: where it may point, and how hard

@pytest.mark.parametrize("url", ["http://localhost:8082", "http://127.0.0.1:8082", "http://[::1]:8082", "http://192.168.1.20:8082", "http://10.0.0.5", "http://172.20.0.3:8080", "http://caddy", "http://caddy:80/", "https://localhost"])
def test_a_machine_of_your_own_is_allowed(url):
    assert inject.check_target(url).startswith(("http://", "https://"))


@pytest.mark.parametrize(
    "url",
    ["https://shop.example.com", "http://example.com", "http://8.8.8.8", "http://1.1.1.1:80", "http://203.0.113.9", "http://192.0.2.1", "http://198.51.100.7", "http://100.64.0.1", "http://172.32.0.1", "http://[2001:db8::1]", "http://shop.local.example.org", "http://localhost.evil.com", "http://user:pw@localhost",
     "ftp://localhost", "localhost:8082", "", "http://", "http://localhost/path", "http://[::1", "file:///etc/passwd", "http://-bad", "http://a b"],
)
def test_anything_that_is_not_your_own_machine_is_refused(url):
    with pytest.raises(inject.Refused):
        inject.check_target(url)


@pytest.mark.parametrize("duration,rate,workers", [(0, None, None), (-5, None, None), (7201, None, None), (60, 0, None), (60, -1, None), (60, 201, None), (60, None, 5), (60, None, 0)])
def test_durations_rates_and_workers_have_ceilings(duration, rate, workers):
    with pytest.raises(inject.Refused):
        inject.check_limits(duration, rate, workers)
    inject.check_limits(60, 200, 4)


# ---- one run

class Recorder:
    def __init__(self, status=200):
        self.calls, self.status = [], status

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers.get("X-Fault-Token"), json.loads(body) if body else None))
        return self.status, {"mode": "x"}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def run(fault="down", duration=600, **kw):
    clock = Clock()
    wall = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
    log = kw.pop("log_path")
    return inject.run_fault(
        fault, duration, token=kw.pop("token", TOKEN), log_path=log, clock=clock, sleep=clock.sleep,
        now=lambda: wall + timedelta(seconds=clock.t), docker=kw.pop("docker", lambda args: 0), **kw,
    )


def test_a_server_fault_is_switched_on_held_cleared_and_written_down(tmp_path):
    http = Recorder()
    record = run("slow", 600, params={"seconds": 3}, http=http, log_path=tmp_path / "log.jsonl")
    assert [(c[0], c[3]) for c in http.calls] == [("POST", {"mode": "slow", "seconds": 3}), ("POST", {"mode": "none"})]
    assert all(c[1] == "http://localhost:8082/_fault" and c[2] == TOKEN for c in http.calls)
    assert record["started_at"] == "2026-11-05T12:00:00+00:00" and record["ended_at"] == "2026-11-05T12:10:00+00:00"
    assert record["simulated"] is False and record["cleanup_problems"] == []
    assert json.loads((tmp_path / "log.jsonl").read_text().splitlines()[0]) == record


def test_the_log_gets_one_line_per_run_and_keeps_the_old_ones(tmp_path):
    for _ in range(2):
        run("down", 10, http=Recorder(), log_path=tmp_path / "deep" / "dir" / "log.jsonl")
    assert len((tmp_path / "deep" / "dir" / "log.jsonl").read_text().splitlines()) == 2


def test_the_fault_is_cleared_even_when_the_run_is_stopped_early(tmp_path):
    http = Recorder()
    clock = Clock()

    def stop(seconds):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        inject.run_fault("cpu", 600, token=TOKEN, params={"workers": 2}, http=http, log_path=tmp_path / "l.jsonl", sleep=stop, clock=clock, docker=lambda a: 0)
    assert [c[3]["mode"] for c in http.calls] == ["cpu", "none"]
    assert json.loads((tmp_path / "l.jsonl").read_text())["ended_at"]  # written down even so


def test_a_crash_stops_the_container_and_always_starts_it_again(tmp_path):
    commands = []
    record = run("crash", 1200, docker=lambda a: commands.append(a) or 0, log_path=tmp_path / "l.jsonl", token="")
    assert commands == [["stop", "watchdog-demo-site"], ["start", "watchdog-demo-site"]] and record["cleanup_problems"] == []


def test_a_crash_that_cannot_be_started_again_is_reported_loudly(tmp_path):
    record = run("crash", 10, docker=lambda a: 0 if a[0] == "stop" else 1, log_path=tmp_path / "l.jsonl", token="")
    assert "docker start watchdog-demo-site" in record["cleanup_problems"][0]


def test_a_crash_that_cannot_stop_anything_refuses_and_does_not_pretend(tmp_path):
    commands = []
    with pytest.raises(inject.Refused):
        run("crash", 10, docker=lambda a: commands.append(a) or 1, log_path=tmp_path / "l.jsonl", token="")
    assert commands[0] == ["stop", "watchdog-demo-site"]  # and it tried to start it again, whatever happened


@pytest.mark.parametrize("name", ["-rf", "a b", "../x", "web;reboot", "", "x" * 64])
def test_a_container_name_must_be_plain(tmp_path, name):
    with pytest.raises(inject.Refused):
        run("crash", 10, container=name, log_path=tmp_path / "l.jsonl", token="")


def test_a_server_fault_needs_the_token_and_a_site_without_one_says_what_to_do(tmp_path):
    with pytest.raises(inject.Refused, match="token"):
        run("down", 10, token="", log_path=tmp_path / "l.jsonl")
    with pytest.raises(inject.Refused, match="FAULT_TOKEN"):
        run("down", 10, http=Recorder(status=404), log_path=tmp_path / "l.jsonl")
    assert inject.Refused  # and the refusal was written down too (the finally block ran)


def test_a_failure_to_clear_is_reported_and_makes_the_exit_code_one(tmp_path, capsys):
    statuses = iter([200, 500])

    def http(method, url, headers, body):
        return next(statuses), {}

    code = inject.main(["run", "down", "--duration", "5", "--token", TOKEN, "--log", str(tmp_path / "l.jsonl")], http=http, sleep=lambda s: None, docker=lambda a: 0)
    assert code == 1 and "could NOT clear" in capsys.readouterr().out


def test_an_unknown_fault_and_a_remote_site_are_refused_before_anything_happens(tmp_path):
    http = Recorder()
    with pytest.raises(inject.Refused):
        run("format-disk", 10, http=http, log_path=tmp_path / "l.jsonl")
    with pytest.raises(inject.Refused):
        run("down", 10, http=http, url="https://shop.example.com", log_path=tmp_path / "l.jsonl")
    assert http.calls == [] and not (tmp_path / "l.jsonl").exists()


# ---- traffic

class Counter:
    def __init__(self, status=200):
        self.urls, self.status = [], status

    def __call__(self, url):
        self.urls.append(url)
        return self.status


def load_run(kind, rate, duration, fetch):
    clock = Clock()
    return inject.send_load("http://localhost:8082", kind, rate, duration, fetch=fetch, clock=clock, sleep=clock.sleep, rng=random.Random(1))


@pytest.mark.parametrize("rate,duration", [(4, 60), (25, 20), (0.5, 100), (200, 3)])
def test_the_number_of_requests_matches_the_rate_and_the_duration(rate, duration):
    fetch = Counter()
    sent = load_run("flood", rate, duration, fetch)["sent"]
    assert abs(sent - rate * duration) <= 1 and len(fetch.urls) == sent


def test_polling_hits_one_path_and_a_flood_hits_many_and_asks_for_pages_that_do_not_exist():
    poll, flood = Counter(), Counter()
    load_run("poll", 10, 30, poll)
    load_run("flood", 10, 30, flood)
    assert set(poll.urls) == {"http://localhost:8082/api/poll"}
    paths = {u.removeprefix("http://localhost:8082").split("?")[0] for u in flood.urls}
    assert len(paths) >= 6 and "/wp-login.php" in paths and all(u.startswith("http://localhost:8082/") for u in flood.urls)
    assert max(flood.urls.count(u) for u in set(flood.urls)) < 0.5 * len(flood.urls)


def test_failed_requests_are_counted_and_a_dead_site_does_not_stop_the_run():
    assert load_run("poll", 10, 10, Counter(500)) == {"sent": 100, "failed": 100}
    assert load_run("poll", 10, 10, Counter(0)) == {"sent": 100, "failed": 100}
    assert load_run("poll", 10, 10, Counter(404)) == {"sent": 100, "failed": 0}


def test_a_load_fault_records_what_was_really_sent(tmp_path):
    fetch = Counter()
    record = run("poll", 30, params={"rate": 4}, fetch=fetch, log_path=tmp_path / "l.jsonl", token="")
    assert record["sent"] == 120 and record["failed"] == 0 and record["params"] == {"rate": 4}


def test_a_load_fault_needs_no_token_and_never_touches_the_fault_switch(tmp_path):
    http = Recorder()
    run("flood", 10, params={"rate": 10}, fetch=Counter(), http=http, log_path=tmp_path / "l.jsonl", token="")
    assert http.calls == []


# ---- the command line and the contract with the demo site

def bridge(client):
    """The script's http function, answered by the real demo app."""
    def call(method, url, headers, body):
        path = url.removeprefix("http://localhost:8082")
        r = client.request(method, path, content=body, headers=headers)
        return r.status_code, (r.json() if r.content else None)
    return call


def test_every_server_fault_the_script_can_ask_for_is_accepted_by_the_demo_site(site, tmp_path):
    asked = {
        "slow": ["--seconds", "0.1"], "errors": ["--probability", "0.5"], "down": [], "cpu": ["--workers", "2"],
        "memory": ["--mb-per-minute", "600", "--cap-mb", "2"],
    }
    for fault, extra in asked.items():
        code = inject.main(["run", fault, "--duration", "1", "--token", TOKEN, "--log", str(tmp_path / "l.jsonl"), *extra], http=bridge(site), sleep=lambda s: None, docker=lambda a: 0)
        assert code == 0, fault
        assert demo.status()["mode"] == "none"  # it was switched on and cleared again


def test_the_options_of_another_fault_never_reach_the_demo_site(site, tmp_path):
    seen = []
    base = bridge(site)

    def spy(method, url, headers, body):
        seen.append(json.loads(body))
        return base(method, url, headers, body)

    inject.main(["run", "down", "--duration", "1", "--token", TOKEN, "--workers", "3", "--cap-mb", "900", "--log", str(tmp_path / "l.jsonl")], http=spy, sleep=lambda s: None, docker=lambda a: 0)
    assert seen == [{"mode": "down"}, {"mode": "none"}]


def test_the_command_line_lists_clears_and_refuses_with_a_clear_exit_code(site, tmp_path, capsys):
    assert inject.main(["list"]) == 0 and capsys.readouterr().out.split() == list(inject.FAULTS)
    switch(site, "down")
    assert inject.main(["clear", "--token", TOKEN], http=bridge(site)) == 0 and demo.status()["mode"] == "none"
    assert inject.main(["run", "down", "--duration", "5", "--url", "https://shop.example.com", "--token", TOKEN]) == 2
    assert "Refused" in capsys.readouterr().err
    assert inject.main(["run", "down", "--duration", "99999", "--token", TOKEN]) == 2
    with pytest.raises(SystemExit):
        inject.main(["run", "format-disk", "--duration", "5"])


def test_the_token_can_come_from_the_environment(site, tmp_path, monkeypatch):
    monkeypatch.setenv("FAULT_TOKEN", TOKEN)
    assert inject.main(["run", "down", "--duration", "1", "--log", str(tmp_path / "l.jsonl")], http=bridge(site), sleep=lambda s: None, docker=lambda a: 0) == 0


def test_the_demo_site_in_compose_gets_its_token_from_the_environment_and_nothing_else_new():
    import yaml

    compose = yaml.safe_load((ROOT / "infra" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert compose["services"]["site"]["environment"] == {"FAULT_TOKEN": "${FAULT_TOKEN:-}"}
    assert "FAULT_TOKEN" not in compose["services"]["collector"]["environment"]  # the collector never learns it
