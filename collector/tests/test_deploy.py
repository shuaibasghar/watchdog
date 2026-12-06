"""Redeploy and rollback: the owner's own commands from a file on this machine, and nothing else."""

import json
import os
import sys

import pytest
from collector import deploy
from collector.actions import Command, Executor
from collector.deploy import DeployConfigError, load

from tests.fakes import DOWN, UP, FakePm2, FakeSite, FakeTime, container

PROGRAM = sys.executable  # an absolute path to a real file that can be run, on any system
posix_only = pytest.mark.skipif(os.name != "posix", reason="file permissions work differently here")


def write(tmp_path, data, name="deploy.json"):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return str(path)


def good(**over):
    return {"web": {"redeploy": [PROGRAM, "-c", "pass"], "rollback": [PROGRAM, "-c", "pass"], **over}}


# ---- reading the file

def test_a_good_file_gives_one_entry_per_name_with_the_default_timeout(tmp_path):
    config = load(write(tmp_path, good()))
    assert list(config.entries) == ["web"] and config.problems == {}
    entry = config.entries["web"]
    assert entry.redeploy == (PROGRAM, "-c", "pass") and entry.timeout_sec == deploy.DEFAULT_TIMEOUT_SEC
    assert entry.command("redeploy") == entry.redeploy and entry.command("rollback") == entry.rollback


def test_an_entry_may_have_only_one_of_the_two_commands(tmp_path):
    entry = load(write(tmp_path, {"web": {"redeploy": [PROGRAM]}})).entries["web"]
    assert entry.rollback is None and entry.command("rollback") is None


@pytest.mark.parametrize("path,why", [("", "no deploy file"), ("/no/such/deploy.json", "does not exist")])
def test_no_file_means_no_deploys(path, why):
    with pytest.raises(DeployConfigError, match=why):
        load(path)


@pytest.mark.parametrize("text,why", [("not json", "not valid JSON"), ("[]", "must be an object"), ('"x"', "must be an object"), ("", "not valid JSON"), ("{", "not valid JSON")])
def test_a_file_that_is_not_an_object_of_entries_is_refused_whole(tmp_path, text, why):
    with pytest.raises(DeployConfigError, match=why):
        load(write(tmp_path, text))


def test_a_huge_file_is_refused(tmp_path):
    with pytest.raises(DeployConfigError, match="too big"):
        load(write(tmp_path, '{"a": "' + "x" * deploy.MAX_FILE_BYTES + '"}'))


@pytest.mark.parametrize(
    "entry,why",
    [
        ("text", "must be an object"),
        ({}, "needs a redeploy or a rollback"),
        ({"redeploy": []}, "must be a list"),
        ({"redeploy": "deploy.sh"}, "must be a list"),
        ({"redeploy": [PROGRAM, 5]}, "plain, non-empty text"),
        ({"redeploy": [PROGRAM, ""]}, "plain, non-empty text"),
        ({"redeploy": [PROGRAM, "a\u0000b"]}, "plain, non-empty text"),
        ({"redeploy": [PROGRAM, "x" * 501]}, "plain, non-empty text"),
        ({"redeploy": [PROGRAM] + ["a"] * 20}, "more than 20"),
        ({"redeploy": ["deploy.sh"]}, "absolute path"),
        ({"redeploy": ["./deploy.sh"]}, "absolute path"),
        ({"redeploy": ["sh", "-c", "rm -rf /"]}, "absolute path"),
        ({"redeploy": [os.path.join(os.path.dirname(PROGRAM), "no-such-program")]}, "does not exist"),
        ({"redeploy": [os.path.dirname(PROGRAM)]}, "does not exist"),  # a folder is not a program
        ({"redeploy": [PROGRAM], "rollbak": [PROGRAM]}, "unknown setting"),
        ({"redeploy": [PROGRAM], "timeout_sec": 5}, "timeout_sec"),
        ({"redeploy": [PROGRAM], "timeout_sec": deploy.MAX_TIMEOUT_SEC + 1}, "timeout_sec"),
        ({"redeploy": [PROGRAM], "timeout_sec": "600"}, "timeout_sec"),
        ({"redeploy": [PROGRAM], "timeout_sec": True}, "timeout_sec"),
        ({"redeploy": [PROGRAM], "timeout_sec": 60.5}, "timeout_sec"),
    ],
)
def test_a_bad_entry_is_named_and_skipped_while_the_others_still_work(tmp_path, entry, why):
    config = load(write(tmp_path, {"bad": entry, "web": {"redeploy": [PROGRAM]}}))
    assert list(config.entries) == ["web"] and why in config.problems["bad"]


@pytest.mark.parametrize("name", ["-rf", "a b", "../x", "web;reboot", "x" * 64, "", "a/b"])
def test_a_key_that_is_not_a_plain_name_is_a_problem_not_an_entry(tmp_path, name):
    config = load(write(tmp_path, {name: {"redeploy": [PROGRAM]}}))
    assert config.entries == {} and len(config.problems) == 1


@posix_only
def test_a_file_anybody_can_write_is_not_used(tmp_path):
    path = write(tmp_path, good())
    os.chmod(path, 0o666)
    with pytest.raises(DeployConfigError, match="anybody"):
        load(path)
    os.chmod(path, 0o640)
    assert "web" in load(path).entries


@posix_only
def test_a_program_anybody_can_write_or_that_cannot_run_is_a_problem(tmp_path):
    script = tmp_path / "deploy.sh"
    script.write_text("#!/bin/sh\ntrue\n")
    os.chmod(script, 0o777)
    assert "anybody" in load(write(tmp_path, {"web": {"redeploy": [str(script)]}})).problems["web"]
    os.chmod(script, 0o644)
    assert "cannot be run" in load(write(tmp_path, {"web": {"redeploy": [str(script)]}})).problems["web"]
    os.chmod(script, 0o755)
    assert "web" in load(write(tmp_path, {"web": {"redeploy": [str(script)]}})).entries


# ---- what a command can see, and how it runs

def test_the_command_gets_a_clean_environment_not_the_collectors_settings(monkeypatch):
    monkeypatch.setenv("COLLECTOR_TOKEN", "wd_secret-token")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    env = deploy.clean_env("redeploy", "web")
    assert env["WATCHDOG_ACTION"] == "redeploy" and env["WATCHDOG_TARGET"] == "web"
    assert "COLLECTOR_TOKEN" not in env and "OPENAI_API_KEY" not in env and "wd_secret-token" not in str(env)


def test_a_real_command_runs_without_a_shell_and_sees_only_the_clean_environment(monkeypatch):
    monkeypatch.setenv("COLLECTOR_TOKEN", "wd_secret-token")
    code = "import os,sys; print(sorted(k for k in os.environ if k.startswith(('COLLECTOR','WATCHDOG')))); print(sys.argv[1:])"
    status, text = deploy.run_command((PROGRAM, "-c", code, "a;b", "$(x)", "&& y"), 30, deploy.clean_env("rollback", "web"))
    assert status == 0 and "COLLECTOR_TOKEN" not in text
    assert "'WATCHDOG_ACTION'" in text and "'WATCHDOG_TARGET'" in text
    assert "['a;b', '$(x)', '&& y']" in text  # the arguments arrive exactly as written: no shell touched them


def test_a_failing_a_missing_and_a_slow_command_each_give_a_plain_answer():
    env = deploy.clean_env("redeploy", "web")
    assert deploy.run_command((PROGRAM, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(3)"), 30, env) == (3, "boom\n")
    assert deploy.run_command((os.path.join(os.path.dirname(PROGRAM), "no-such-program"),), 30, env)[0] in (126, 127)
    code, text = deploy.run_command((PROGRAM, "-c", "import time; time.sleep(30)"), 1, env)
    assert code == 124 and "took longer" in text


def test_a_command_gets_no_input():
    code = "import sys; print(repr(sys.stdin.read()))"
    assert deploy.run_command((PROGRAM, "-c", code), 30, deploy.clean_env("redeploy", "web")) == (0, "''\n")


# ---- the executor

class World:
    """A container (or process) whose state changes once the deploy command has run."""

    def __init__(self, before, after, label=True, exit_code=0, output="ok"):
        self.before, self.after, self.ran, self.calls = before, after, False, []
        self.exit_code, self.output = exit_code, output
        self.label = label

    # the container runtime
    def inspect(self, name):
        states = self.after if self.ran else [self.before]
        state = states[min(self.polls, len(states) - 1)] if self.ran else self.before
        if self.ran:
            self.polls += 1
        return state

    polls = 0

    def restart(self, name):
        raise AssertionError("a deploy must never use the restart call")

    # the command runner
    def run(self, argv, timeout, env):
        self.calls.append((argv, timeout, env))
        self.ran = True
        return self.exit_code, self.output


def executor(world, tmp_path, config=None, *, site=None, pm2=None, allowlist=(), verify=30):
    t = FakeTime()
    path = write(tmp_path, config if config is not None else good())
    exe = Executor(
        containers=world, pm2=pm2 or FakePm2({}), pm2_allowlist=frozenset(allowlist), site_url="http://site.example", verify_sec=60,
        site_check=site or FakeSite([UP]), clock=t.clock, sleep=t.sleep, deploy_config=path, deploy_verify_sec=verify, deploy_runner=world.run,
    )
    return exe


def cmd(action="redeploy", target="web", **params):
    return Command(id="c1", action=action, target=target, params=params)


def test_a_redeploy_runs_the_owners_command_waits_for_the_container_and_the_site(tmp_path):
    world = World(container(), [container(running=False), container(restarting=True), container(health="starting"), container()])
    result = executor(world, tmp_path).run(cmd())
    assert result.ok and result.error is None
    assert "Redeployed web" in result.output and "running again after 3 s" in result.output and "HTTP 200" in result.output
    [(argv, timeout, env)] = world.calls
    assert argv == (PROGRAM, "-c", "pass") and timeout == deploy.DEFAULT_TIMEOUT_SEC
    assert env["WATCHDOG_ACTION"] == "redeploy" and env["WATCHDOG_TARGET"] == "web" and "COLLECTOR_TOKEN" not in env


def test_a_rollback_runs_the_rollback_command_not_the_redeploy_one(tmp_path):
    cfg = {"web": {"redeploy": [PROGRAM, "-c", "redeploy"], "rollback": [PROGRAM, "-c", "rollback"], "timeout_sec": 90}}
    world = World(container(), [container()])
    result = executor(world, tmp_path, cfg).run(cmd("rollback"))
    assert result.ok and "Rolled back web" in result.output
    assert world.calls[0][0] == (PROGRAM, "-c", "rollback") and world.calls[0][1] == 90


def test_a_pm2_process_is_deployed_when_it_is_on_the_list(tmp_path):
    class NoDocker:
        def inspect(self, name):
            return None

    pm2 = FakePm2({"api": "online"})
    world = World(None, [None])
    exe = executor(world, tmp_path, {"api": {"redeploy": [PROGRAM, "-c", "pass"]}}, pm2=pm2, allowlist=("api",))
    exe._containers = NoDocker()
    pm2.after = [{"api": "stopped"}, {"api": "online"}]
    pm2.restarted = ["marks that the command ran"]
    result = exe.run(cmd(target="api"))
    assert result.ok and "Redeployed api" in result.output


def test_a_container_without_a_label_is_redeployed_too(tmp_path):
    world = World(container(allowed=False), [container()])
    assert executor(world, tmp_path).run(cmd()).ok and world.calls


def test_an_unknown_container_that_is_not_pm2_either_fails_and_nothing_runs(tmp_path):
    world = World(None, [None])
    result = executor(world, tmp_path).run(cmd())
    assert not result.ok and "There is no container or PM2 process named web" in result.error and world.calls == []


def test_no_deploy_file_or_no_entry_or_no_command_is_a_refusal_and_nothing_runs(tmp_path):
    world = World(container(), [container()])
    exe = executor(world, tmp_path)
    exe._deploy_config = ""
    assert "no deploy file" in exe.run(cmd()).error
    exe._deploy_config = write(tmp_path, good(), "other.json")
    assert "no redeploy command for worker" in exe.run(cmd(target="worker")).error
    exe._deploy_config = write(tmp_path, {"web": {"redeploy": [PROGRAM]}}, "only-redeploy.json")
    assert "no rollback command for web" in exe.run(cmd("rollback")).error
    exe._deploy_config = write(tmp_path, {"web": {"redeploy": ["deploy.sh"]}}, "bad.json")
    result = exe.run(cmd())
    assert not result.ok and "absolute path" in result.error
    assert world.calls == []


def test_the_file_is_read_again_for_every_command(tmp_path):
    world = World(container(), [container()])
    exe = executor(world, tmp_path)
    exe._deploy_config = write(tmp_path, {"web": {"redeploy": [PROGRAM, "-c", "one"]}}, "edited.json")
    exe.run(cmd())
    write(tmp_path, {"web": {"redeploy": [PROGRAM, "-c", "two"]}}, "edited.json")
    world.ran = False
    exe.run(cmd())
    assert [c[0][2] for c in world.calls] == ["one", "two"]


def test_a_command_that_fails_is_reported_with_the_end_of_its_output_and_the_way_back(tmp_path):
    world = World(container(), [container()], exit_code=2, output="step 1 ok " + "." * 150 + "\nERROR: image web:2.1 not found in registry")
    result = executor(world, tmp_path).run(cmd())
    assert not result.ok and "failed (exit 2)" in result.error and "image web:2.1 not found" in result.error and "A rollback can be requested" in result.error
    assert "step 1" not in result.error  # only the end of the output


def test_a_failed_rollback_does_not_promise_another_rollback(tmp_path):
    world = World(container(), [container()], exit_code=1, output="no")
    assert "rollback can be requested" not in executor(world, tmp_path).run(cmd("rollback")).error


def test_without_a_rollback_command_a_failed_redeploy_does_not_mention_one(tmp_path):
    world = World(container(), [container()], exit_code=1, output="no")
    result = executor(world, tmp_path, {"web": {"redeploy": [PROGRAM]}}).run(cmd())
    assert not result.ok and "rollback" not in result.error.replace("The redeploy command failed", "")


def test_a_command_that_leaks_a_secret_in_its_output_does_not_pass_it_on(tmp_path):
    world = World(container(), [container()], exit_code=1, output="login failed for password=hunter2supersecret and token sk-abcdefghijklmnopqrstuvwxyz0123")
    error = executor(world, tmp_path).run(cmd()).error
    assert "hunter2supersecret" not in error and "abcdefghijklmnopqrstuvwxyz0123" not in error


def test_a_command_that_ran_but_the_container_never_comes_back_fails_and_names_the_way_back(tmp_path):
    world = World(container(), [container(running=False)])
    result = executor(world, tmp_path, verify=20).run(cmd())
    assert not result.ok and "did not come back up within 20 s" in result.error and "A rollback can be requested" in result.error


def test_a_deploy_that_leaves_the_container_unhealthy_is_a_failure(tmp_path):
    world = World(container(health="healthy"), [container(health="unhealthy")])
    assert not executor(world, tmp_path, verify=10).run(cmd()).ok


def test_the_container_is_up_but_the_site_does_not_answer_is_a_failure_with_the_right_words(tmp_path):
    world = World(container(), [container()])
    result = executor(world, tmp_path, site=FakeSite([DOWN]), verify=15).run(cmd())
    assert not result.ok and "Redeployed and running, but the site is still not answering after 15 s" in result.error
    result = executor(World(container(), [container()]), tmp_path, site=FakeSite([DOWN]), verify=15).run(cmd("rollback"))
    assert "Rolled back and running, but the site is still not answering" in result.error


def test_the_site_gets_time_to_start_answering_after_a_deploy(tmp_path):
    world = World(container(), [container()])
    assert executor(world, tmp_path, site=FakeSite([DOWN, DOWN, UP])).run(cmd()).ok


def test_the_verify_time_of_a_deploy_is_its_own_and_not_the_restart_time(tmp_path):
    world = World(container(), [container(running=False)])
    exe = executor(world, tmp_path, verify=45)
    assert "within 45 s" in exe.run(cmd()).error  # the restart time in this executor is 60


@pytest.mark.parametrize("action", ["redeploy", "rollback"])
def test_a_deploy_with_parameters_or_a_bad_name_is_refused_before_anything_else(tmp_path, action):
    world = World(container(), [container()])
    exe = executor(world, tmp_path)
    assert "no extra parameters" in exe.run(cmd(action, tag="latest")).error
    assert "plain container or process name" in exe.run(cmd(action, target="-rf")).error
    assert "plain container or process name" in exe.run(cmd(action, target="web;reboot")).error
    assert world.calls == []


def test_the_restart_call_is_never_used_by_a_deploy(tmp_path):
    world = World(container(), [container()])
    assert executor(world, tmp_path).run(cmd()).ok  # World.restart raises if it is called


# ---- a whole app: no label on a container is needed, every container named in "verify" must be running again

class App:
    """Several containers; they are all down until the app command has run, then they come back one after the other."""

    def __init__(self, names, back_after=2, exit_code=0):
        self.names, self.back_after, self.exit_code = names, back_after, exit_code
        self.ran, self.polls, self.calls = False, 0, []

    def inspect(self, name):
        if not self.ran:
            return container(running=False)
        self.polls += 1
        return container() if self.polls > self.back_after * len(self.names) else container(running=False)

    def restart(self, name):
        raise AssertionError("an app deploy must never use the restart call")

    def run(self, argv, timeout, env):
        self.calls.append((argv, env))
        self.ran = True
        return self.exit_code, "done"


def app_entry(verify):
    return {"app-shop": {"redeploy": [PROGRAM, "-c", "redeploy"], "rollback": [PROGRAM, "-c", "rollback"], "verify": verify}}


def test_a_whole_app_is_redeployed_and_every_container_of_it_must_be_back(tmp_path):
    app = App(["shop-web-1", "shop-db-1"])
    result = executor(app, tmp_path, app_entry(["shop-web-1", "shop-db-1"])).run(cmd(target="app-shop"))
    assert result.ok and "Redeployed app-shop" in result.output
    assert app.calls[0][1]["WATCHDOG_TARGET"] == "app-shop" and "COLLECTOR_TOKEN" not in app.calls[0][1]


def test_a_whole_app_is_not_called_back_while_one_of_its_containers_is_still_down(tmp_path):
    app = App(["shop-web-1"], back_after=10_000)
    result = executor(app, tmp_path, app_entry(["shop-web-1"]), verify=10).run(cmd(target="app-shop"))
    assert not result.ok and "Not every container of app-shop came back up" in result.error


def test_a_whole_app_rollback_runs_the_rollback_command(tmp_path):
    app = App(["shop-web-1"], back_after=0)
    result = executor(app, tmp_path, app_entry(["shop-web-1"])).run(cmd("rollback", target="app-shop"))
    assert result.ok and "Rolled back app-shop" in result.output and app.calls[0][0] == (PROGRAM, "-c", "rollback")


def test_a_failing_app_command_is_reported_with_its_output_and_nothing_is_verified(tmp_path):
    app = App(["shop-web-1"], exit_code=2)
    result = executor(app, tmp_path, app_entry(["shop-web-1"])).run(cmd(target="app-shop"))
    assert not result.ok and "failed (exit 2)" in result.error and app.polls == 0


def test_a_site_that_answers_502_after_a_redeploy_says_so_and_points_at_the_web_server_in_front(tmp_path):
    from collector.site_check import SiteCheck

    bad_gateway = SiteCheck(is_up=False, http_status=502, response_time_ms=27)
    result = executor(World(container(), [container()]), tmp_path, site=FakeSite([bad_gateway]), verify=15).run(cmd())
    assert not result.ok and "last answer: HTTP 502" in result.error and "still points at the old containers" in result.error and "Restart the proxy's container" in result.error
    assert "A rollback can be requested" in result.error
    refused = SiteCheck(is_up=False, http_status=None, response_time_ms=None, error_kind="refused")
    result = executor(World(container(), [container()]), tmp_path, site=FakeSite([refused]), verify=15).run(cmd())
    assert "last try: refused" in result.error and "Nothing answers on the site's address" in result.error
