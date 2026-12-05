import json

import httpx
import pytest
from collector.actions import (
    ACTIONS,
    ActionFailed,
    Command,
    DockerApi,
    DockerCli,
    Executor,
    Pm2,
    parse_inspect,
)

from tests.fakes import DOWN, UP, FakeContainers, FakePm2, FakeSite, FakeTime, container


def make(containers=None, pm2=None, *, allowlist=("api",), site=None, verify=60, shell=None):
    t = FakeTime()
    site = site or FakeSite([UP])
    executor = Executor(
        containers=containers or FakeContainers(container()), pm2=pm2 or FakePm2({"api": "online"}),
        pm2_allowlist=frozenset(allowlist), site_url="http://site.example", verify_sec=verify, site_check=site, clock=t.clock, sleep=t.sleep,
        shell_runner=shell,
    )
    return executor, t, site


def cmd(action="restart_container", target="web", **params):
    return Command(id="c1", action=action, target=target, params=params)


# ---- a restart that works

def test_a_container_restart_is_verified_and_reported_in_plain_words():
    containers = FakeContainers(container(), [container(running=False), container(restarting=True), container()])
    executor, t, _ = make(containers)
    result = executor.run(cmd())
    assert result.ok and result.error is None and containers.restarted == ["web"]
    assert "Restarted container web" in result.output and "running again after 2 s" in result.output and "HTTP 200 in 180 ms" in result.output


def test_it_waits_for_the_health_check_to_pass():
    containers = FakeContainers(container(health="healthy"), [container(health="starting"), container(health="starting"), container(health="healthy")])
    assert make(containers)[0].run(cmd()).ok
    unhealthy = FakeContainers(container(), [container(health="unhealthy")])
    result = make(unhealthy, verify=5)[0].run(cmd())
    assert not result.ok and "did not come back up" in result.error


def test_a_pm2_restart_is_verified():
    pm2 = FakePm2({"api": "online"}, [{"api": "stopped"}, {"api": "launching"}, {"api": "online"}])
    executor, _, _ = make(pm2=pm2)
    result = executor.run(cmd("restart_pm2_process", "api"))
    assert result.ok and pm2.restarted == ["api"] and "Restarted PM2 process api" in result.output


def test_the_site_gets_time_to_start_answering():
    executor, _, site = make(site=FakeSite([DOWN, DOWN, UP]))
    result = executor.run(cmd())
    assert result.ok and site.calls == 3


# ---- the restart did not fix it, and the report says so

def test_a_container_that_never_comes_back_is_a_failure_with_the_reason():
    containers = FakeContainers(container(), [container(running=False)])
    result = make(containers, verify=10)[0].run(cmd())
    assert not result.ok and "web did not come back up within 10 s" in result.error


def test_running_but_the_site_still_down_is_a_failure_not_a_success():
    result = make(site=FakeSite([DOWN]), verify=10)[0].run(cmd())
    assert not result.ok and "still not answering after 10 s" in result.error and result.output == ""


def test_the_time_for_both_checks_is_shared_not_doubled():
    containers = FakeContainers(container(), [container(running=False)] * 5 + [container()])
    executor, t, _ = make(containers, site=FakeSite([DOWN]), verify=10)
    result = executor.run(cmd())
    assert not result.ok and t.now <= 12  # one 10 second budget in total


def test_a_missing_container_or_process_is_a_failure():
    assert "no container named web" in make(FakeContainers(None))[0].run(cmd()).error
    assert "no PM2 process named ghost" in make(allowlist=("ghost",))[0].run(cmd("restart_pm2_process", "ghost")).error


def test_docker_and_pm2_errors_become_failures_not_crashes():
    boom = FakeContainers(container(), restart_error=ActionFailed("Docker answered HTTP 500 to the restart."))
    assert make(boom)[0].run(cmd()).error == "Docker answered HTTP 500 to the restart."
    pm2 = FakePm2({"api": "online"}, restart_error=ActionFailed("pm2 restart failed: boom"))
    assert "pm2 restart failed" in make(pm2=pm2)[0].run(cmd("restart_pm2_process", "api")).error


def test_an_unreachable_docker_is_explained_without_details():
    class Down(FakeContainers):
        def inspect(self, name):
            raise httpx.ConnectError("[Errno 111] connection refused to /var/run/docker.sock")

    result = make(Down(None))[0].run(cmd())
    assert not result.ok and "Could not reach Docker" in result.error and "/var/run" not in result.error


def test_an_unexpected_error_is_reported_generically_and_never_raised():
    class Broken(FakeContainers):
        def inspect(self, name):
            raise RuntimeError("secret internal path /root/.docker/config.json")

    result = make(Broken(None))[0].run(cmd())
    assert not result.ok and "secret" not in result.error and "unexpected error" in result.error


# ---- full control: no label and no allowlist (the owner's approval is the check)

def test_any_container_can_be_restarted_stopped_or_started_without_a_label():
    containers = FakeContainers(container(allowed=False))
    assert make(containers)[0].run(cmd()).ok and containers.restarted == ["web"]
    for action in ("stop_container", "start_container"):
        other = FakeContainers(container(allowed=False, running=action == "stop_container"), [container(allowed=False, running=action != "stop_container")])
        assert make(other)[0].run(cmd(action)).ok


def test_any_pm2_process_can_be_acted_on_without_a_list():
    pm2 = FakePm2({"api": "online", "db": "online"})
    assert make(pm2=pm2, allowlist=())[0].run(cmd("restart_pm2_process", "db")).ok and pm2.restarted == ["db"]


def test_the_collector_acts_by_default_and_reads_code_by_default():
    from collector.config import Settings

    s = Settings(collector_token="t", site_url="http://x")
    assert s.allow_actions is True and s.allow_code_read is True


# ---- run any command, change any file (after approval)

def test_a_command_runs_and_its_exit_code_and_output_come_back_cleaned():
    seen = []

    def shell(command, timeout):
        seen.append(command)
        return 0, "Filesystem  Size\n/dev/sda1  50G\npassword=hunter2\n"

    result = make(shell=shell)[0].run(Command("c1", "run_command", "cmd-1a2b3c4d5e", {"command": "df -h && cat x"}))
    assert result.ok and seen == ["df -h && cat x"] and "exit code 0" in result.output and "/dev/sda1" in result.output
    assert "hunter2" not in result.output


def test_a_failing_command_is_a_failure_with_its_output():
    result = make(shell=lambda c, t: (2, "ls: cannot access 'nope': No such file"))[0].run(Command("c1", "run_command", "cmd-1", {"command": "ls nope"}))
    assert not result.ok and "exit code 2" in result.error and "No such file" in result.error


def test_a_real_shell_command_runs(tmp_path):
    from collector import freeform

    if not __import__("os").path.exists("/bin/sh"):
        pytest.skip("no /bin/sh here")
    ok, text = freeform.run_command("echo hello", timeout=10)
    assert ok and "hello" in text


@pytest.mark.parametrize("params", [{}, {"command": ""}, {"command": "ls", "extra": 1}, {"cmd": "ls"}])
def test_a_command_with_wrong_parameters_is_refused(params):
    ran = []
    result = make(shell=lambda c, t: ran.append(c) or (0, ""))[0].run(Command("c1", "run_command", "cmd-1", params))
    assert not result.ok and "run_command needs" in result.error and ran == []


def test_a_file_change_replaces_exactly_once_and_keeps_a_copy(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("a = 1\nb = 2\n", encoding="utf-8")
    result = make()[0].run(Command("c1", "write_file", "file-1", {"path": str(target), "old": "b = 2", "new": "b = 3"}))
    assert result.ok and target.read_text(encoding="utf-8") == "a = 1\nb = 3\n"
    assert (tmp_path / "app.py.watchdog-bak").read_text(encoding="utf-8") == "a = 1\nb = 2\n"
    assert "-b = 2" in result.output and "+b = 3" in result.output


def test_a_file_change_whose_text_is_missing_or_repeated_changes_nothing(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("x\nx\n", encoding="utf-8")
    for old in ("x", "y"):
        result = make()[0].run(Command("c1", "write_file", "file-1", {"path": str(target), "old": old, "new": "z"}))
        assert not result.ok and "exactly once" in result.error
    assert target.read_text(encoding="utf-8") == "x\nx\n"


def test_a_whole_file_can_be_written_and_a_new_one_created(tmp_path):
    target = tmp_path / "new.conf"
    result = make()[0].run(Command("c1", "write_file", "file-1", {"path": str(target), "content": "port 80\n"}))
    assert result.ok and target.read_text(encoding="utf-8") == "port 80\n" and "a new file" in result.output


def test_a_relative_path_is_refused():
    result = make()[0].run(Command("c1", "write_file", "file-1", {"path": "app.py", "content": "x"}))
    assert not result.ok and "full path" in result.error


@pytest.mark.parametrize("action", ["delete_server", "RESTART_CONTAINER", "", "exec", "restart-container"])
def test_an_action_that_is_not_one_of_the_four_is_refused(action):
    containers = FakeContainers(container())
    result = make(containers)[0].run(cmd(action))
    assert not result.ok and "not on the allowed list" in result.error and containers.inspected == []


@pytest.mark.parametrize("action", ["redeploy", "rollback"])
def test_redeploy_and_rollback_are_refused_when_the_collector_has_no_deploy_file(action):
    containers = FakeContainers(container())
    result = make(containers)[0].run(cmd(action))
    assert not result.ok and "no deploy file" in result.error and containers.restarted == []


@pytest.mark.parametrize("params", [{"force": True}, {"flags": "-rf"}, {"unexpected": None}])
def test_extra_parameters_are_refused(params):
    containers = FakeContainers(container())
    result = make(containers)[0].run(Command("c1", "restart_container", "web", params))
    assert not result.ok and "no extra parameters" in result.error and containers.inspected == []


@pytest.mark.parametrize(
    "target", ["", " web", "web ", "-rf", "--all", "../web", "/var/run/docker.sock", "web;reboot", "web && id", "$(id)", "`id`", "a b", "web\n", "wëb", "x" * 64, None, 5],
)
def test_a_target_that_is_not_a_plain_name_is_refused_before_docker_is_asked(target):
    containers = FakeContainers(container())
    pm2 = FakePm2({"api": "online"})
    executor, _, _ = make(containers, pm2)
    for action in ("restart_container", "restart_pm2_process"):
        result = executor.run(Command("c1", action, target))  # type: ignore[arg-type]
        assert not result.ok and "plain container or process name" in result.error
    assert containers.inspected == [] and pm2.restarted == []


def test_the_action_names_are_exactly_the_agreed_ones():
    assert ACTIONS == (
        "restart_container", "restart_pm2_process", "redeploy", "rollback",
        "stop_container", "start_container", "stop_pm2_process", "start_pm2_process",
        "run_command", "write_file",
    )


# ---- stop and start

def test_a_container_stop_is_checked_and_the_site_is_looked_at_once_not_waited_for():
    containers = FakeContainers(container(), [container(running=True), container(running=False)])
    executor, _, site = make(containers, site=FakeSite([DOWN]))
    result = executor.run(cmd("stop_container"))
    assert result.ok and containers.stopped == ["web"] and containers.restarted == []
    assert "Stopped container web" in result.output and "the site does not answer right now" in result.output and site.calls == 1


def test_a_stop_that_a_restart_policy_undoes_is_reported_as_failed():
    containers = FakeContainers(container(), [container(running=True)])
    result = make(containers, verify=5)[0].run(cmd("stop_container"))
    assert not result.ok and "did not stay stopped" in result.error


def test_a_container_start_waits_until_it_runs_and_is_healthy():
    containers = FakeContainers(container(running=False), [container(running=False), container(health="starting"), container(health="healthy")])
    result = make(containers)[0].run(cmd("start_container"))
    assert result.ok and containers.started == ["web"] and "Started container web" in result.output and "HTTP 200" in result.output


def test_pm2_stop_and_start_are_checked():
    pm2 = FakePm2({"api": "online"}, [{"api": "stopping"}, {"api": "stopped"}])
    result = make(pm2=pm2)[0].run(cmd("stop_pm2_process", "api"))
    assert result.ok and pm2.stopped == ["api"] and "Stopped PM2 process api" in result.output
    pm2 = FakePm2({"api": "stopped"}, [{"api": "launching"}, {"api": "online"}])
    assert make(pm2=pm2)[0].run(cmd("start_pm2_process", "api")).ok and pm2.started == ["api"]
    missing = make(pm2=FakePm2({"db": "online"}))[0].run(cmd("stop_pm2_process", "ghost"))
    assert not missing.ok and "no PM2 process named ghost" in missing.error


def test_stop_and_start_through_the_docker_api_and_the_program():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(304 if request.url.path.endswith("/start") else 204)

    api = DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)))
    api.stop("web")
    api.start("web")  # 304: already running is fine
    assert seen == [("POST", "/containers/web/stop"), ("POST", "/containers/web/start")]
    calls = []
    cli = DockerCli(runner=lambda args, t: (calls.append(args), (0, ""))[1])
    cli.stop("web")
    cli.start("web")
    assert calls == [["docker", "stop", "-t", "10", "web"], ["docker", "start", "web"]]
    runs = []
    Pm2(runner=lambda args, t: (runs.append(args), (0, ""))[1]).stop("api")
    assert runs == [["pm2", "stop", "api"]]


# ---- talking to Docker

INSPECT = {"Config": {"Labels": {"watchdog.allow": "true", "other": "x"}}, "State": {"Running": True, "Restarting": False, "Health": {"Status": "healthy"}}}


def test_inspect_output_is_read_the_same_from_the_api_and_the_program():
    for data in (INSPECT, [INSPECT]):
        info = parse_inspect(data)
        assert info.labels["watchdog.allow"] == "true" and info.running and not info.restarting and info.health == "healthy"
    bare = parse_inspect({"Config": {"Labels": None}, "State": {}})
    assert bare.labels == {} and not bare.running and bare.health is None
    for bad in (None, "x", [], 5):
        with pytest.raises(ActionFailed):
            parse_inspect(bad)


def docker_api(handler):
    return DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)))


def test_the_http_api_reads_and_restarts():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.method == "GET":
            return httpx.Response(200, json=INSPECT) if request.url.path == "/containers/web/json" else httpx.Response(404, json={"message": "No such container"})
        return httpx.Response(204)

    api = docker_api(handler)
    assert api.inspect("web").running and api.inspect("ghost") is None
    api.restart("web")
    assert seen[-1] == ("POST", "/containers/web/restart", {"t": "10"})


def test_the_http_api_errors_are_failures():
    api = docker_api(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(ActionFailed, match="HTTP 500"):
        api.inspect("web")
    with pytest.raises(ActionFailed, match="HTTP 500"):
        api.restart("web")
    with pytest.raises(ActionFailed, match="no such container"):
        docker_api(lambda r: httpx.Response(404)).restart("web")


def test_a_name_is_encoded_in_the_url_so_it_cannot_change_the_path():
    seen = []
    api = docker_api(lambda r: (seen.append(r.url.raw_path.decode()), httpx.Response(404))[1])
    api.inspect("a/../b")
    assert seen == [b"/containers/a%2F..%2Fb/json".decode()]


def test_the_docker_program_is_called_with_a_fixed_argument_list():
    calls = []

    def runner(args, timeout):
        calls.append(args)
        return (0, json.dumps([INSPECT])) if args[1] == "inspect" else (0, "web")

    cli = DockerCli(runner)
    assert cli.inspect("web").labels["watchdog.allow"] == "true"
    cli.restart("web")
    assert calls == [["docker", "inspect", "web"], ["docker", "restart", "-t", "10", "web"]]
    assert all(isinstance(part, str) for call in calls for part in call)


def test_the_docker_program_failures():
    assert DockerCli(lambda a, t: (1, "Error: No such object: ghost")).inspect("ghost") is None
    with pytest.raises(ActionFailed, match="inspect failed"):
        DockerCli(lambda a, t: (1, "permission denied")).inspect("web")
    with pytest.raises(ActionFailed, match="could not be read"):
        DockerCli(lambda a, t: (0, "not json")).inspect("web")
    with pytest.raises(ActionFailed, match="restart failed"):
        DockerCli(lambda a, t: (1, "boom")).restart("web")
    with pytest.raises(ActionFailed, match="not installed"):
        DockerCli(lambda a, t: (127, "docker is not installed or not on the PATH")).restart("web")


# ---- talking to PM2

JLIST = [{"name": "api", "pm2_env": {"status": "online"}}, {"name": "worker", "pm2_env": {"status": "stopped"}}, "junk", {"name": None}]


def test_pm2_statuses_are_read_even_with_a_notice_before_the_json():
    out = "[PM2] Spawning PM2 daemon\n" + json.dumps(JLIST)
    statuses = Pm2(lambda a, t: (0, out)).statuses()
    assert statuses["api"] == "online" and statuses["worker"] == "stopped"


def test_pm2_is_called_with_a_fixed_argument_list():
    calls = []
    pm2 = Pm2(lambda args, timeout: (calls.append(args), (0, "[]"))[1])
    pm2.statuses()
    pm2.restart("api")
    assert calls == [["pm2", "jlist"], ["pm2", "restart", "api"]]


def test_pm2_failures():
    with pytest.raises(ActionFailed, match="jlist failed"):
        Pm2(lambda a, t: (1, "boom")).statuses()
    with pytest.raises(ActionFailed, match="could not be read"):
        Pm2(lambda a, t: (0, "[not json")).statuses()
    with pytest.raises(ActionFailed, match="restart failed"):
        Pm2(lambda a, t: (1, "boom")).restart("api")
    assert Pm2(lambda a, t: (0, "no json here")).statuses() == {}


# ---- running programs

def test_programs_are_run_without_a_shell_and_with_a_time_limit(monkeypatch):
    import subprocess

    from collector.actions import run_program

    seen = {}

    def fake_run(args, **kwargs):
        seen.update(kwargs, args=args)
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert run_program(["docker", "restart", "web"], 12) == (0, "ok")
    assert seen["shell"] is False and seen["timeout"] == 12 and seen["args"] == ["docker", "restart", "web"] and seen["capture_output"] is True


def test_a_program_that_is_missing_slow_or_failing_is_reported_not_raised():
    import sys

    from collector.actions import run_program

    code, text = run_program(["definitely-not-an-installed-program-xyz"], 5)
    assert code == 127 and "not installed" in text
    code, text = run_program([sys.executable, "-c", "import time; time.sleep(5)"], 0.5)
    assert code == 124 and "longer than" in text
    code, text = run_program([sys.executable, "-c", "import sys; sys.stderr.write('bad thing'); sys.exit(3)"], 10)
    assert code == 3 and "bad thing" in text
    assert run_program([sys.executable, "-c", "print('fine')"], 10) == (0, "fine\n")
