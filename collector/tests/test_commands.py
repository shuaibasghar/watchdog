import threading
from collections import deque

import httpx
import pytest
from collector.actions import ActionResult, Command, Executor
from collector.commands import MONITOR_ONLY, CommandApi, handle_one, run_poller
from collector.config import Settings
from pydantic import ValidationError

from tests.fakes import UP, FakeContainers, FakePm2, FakeSite, FakeTime, container

TOKEN = "wd_secret_token_value"


def api_with(handler, sleeps=None):
    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"Authorization": f"Bearer {TOKEN}"})
    return CommandApi("http://api.example", TOKEN, client=client, sleep=(sleeps.append if sleeps is not None else (lambda s: None)))


def command_json(**over):
    return {"command": {"id": "c1", "action": "restart_container", "target": "web", "params": {}, **over}}


def executor(containers=None):
    t = FakeTime()
    return Executor(
        containers=containers or FakeContainers(container()), pm2=FakePm2({"api": "online"}), pm2_allowlist=frozenset({"api"}),
        site_url="http://site.example", verify_sec=10, site_check=FakeSite([UP]), clock=t.clock, sleep=t.sleep,
    ), t


# ---- asking for work

def test_it_asks_with_the_token_and_reads_a_command():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers["authorization"]))
        return httpx.Response(200, json=command_json())

    command = api_with(handler).next()
    assert command == Command("c1", "restart_container", "web", {})
    assert seen == [("GET", "http://api.example/commands/next", f"Bearer {TOKEN}")]


def test_nothing_to_do_is_none():
    assert api_with(lambda r: httpx.Response(200, json={"command": None})).next() is None


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(404), httpx.Response(200, text="not json"), httpx.Response(200, json=[]), httpx.Response(200, json={"command": "x"}),
     httpx.Response(200, json={"command": {"id": 5, "action": "a", "target": "t"}}), httpx.Response(200, json={"command": {"id": "c", "action": None, "target": "t"}}),
     httpx.Response(200, json={"command": {"id": "c", "action": "a"}})],
)
def test_an_answer_that_is_wrong_or_unreadable_is_ignored_not_run(response):
    assert api_with(lambda r: response).next() is None


def test_an_unreachable_api_is_not_an_error():
    def down(request):
        raise httpx.ConnectError("refused")

    assert api_with(down).next() is None


def test_a_rejected_token_is_noticed_and_never_logged(caplog):
    api = api_with(lambda r: httpx.Response(401))
    with caplog.at_level("ERROR"):
        assert api.next() is None
    assert api.auth_failed and TOKEN not in caplog.text and "COLLECTOR_TOKEN" in caplog.text
    api2 = api_with(lambda r: httpx.Response(200, json={"command": None}))
    api2.auth_failed = True
    api2.next()
    assert not api2.auth_failed


def test_extra_parameters_from_the_api_are_kept_so_the_executor_can_refuse_them():
    command = api_with(lambda r: httpx.Response(200, json=command_json(params={"force": True}))).next()
    assert command.params == {"force": True}
    odd = api_with(lambda r: httpx.Response(200, json=command_json(params="x"))).next()
    assert odd.params  # not empty: it will be refused


# ---- reporting

def test_the_result_is_sent_with_its_output_or_error():
    bodies = []

    def handler(request: httpx.Request):
        bodies.append((request.url.path, request.read()))
        return httpx.Response(200, json={"status": "done"})

    api = api_with(handler)
    assert api.report("c1", ActionResult(True, output="restarted")) and api.report("c2", ActionResult(False, error="no container"))
    import json

    assert [(p, json.loads(b)) for p, b in bodies] == [
        ("/commands/c1/result", {"status": "done", "output": "restarted"}),
        ("/commands/c2/result", {"status": "failed", "error": "no container"}),
    ]


def test_a_busy_or_broken_api_is_retried_with_a_growing_wait_then_it_works():
    answers = iter([httpx.Response(503), httpx.ConnectError("x"), httpx.Response(200, json={})])
    calls, sleeps = [], []

    def handler(request):
        calls.append(1)
        item = next(answers)
        if isinstance(item, Exception):
            raise item
        return item

    assert api_with(handler, sleeps).report("c1", ActionResult(True)) is True
    assert len(calls) == 3 and sleeps == [2.0, 4.0]


def test_it_gives_up_after_four_tries():
    calls, sleeps = [], []
    api = api_with(lambda r: (calls.append(1), httpx.Response(500))[1], sleeps)
    assert api.report("c1", ActionResult(True)) is False and len(calls) == 4 and len(sleeps) == 3


@pytest.mark.parametrize("status", [404, 409, 422, 401])
def test_an_answer_that_says_no_is_not_retried(status):
    calls = []
    api = api_with(lambda r: (calls.append(1), httpx.Response(status))[1])
    assert api.report("c1", ActionResult(True)) is False and len(calls) == 1


# ---- one round

def run_round(response_command, allow=True, ex=None, seen=None):
    reports = []

    def handler(request: httpx.Request):
        if request.method == "GET":
            return httpx.Response(200, json=response_command)
        import json

        reports.append((request.url.path, json.loads(request.read())))
        return httpx.Response(200, json={})

    ex, _ = (ex, None) if ex else executor()
    handled = handle_one(api_with(handler), ex, allow, seen if seen is not None else deque(maxlen=10))
    return handled, reports


def test_an_approved_command_is_run_and_its_result_reported():
    containers = FakeContainers(container())
    handled, reports = run_round(command_json(), ex=executor(containers)[0])
    assert handled and containers.restarted == ["web"]
    assert reports[0][0] == "/commands/c1/result" and reports[0][1]["status"] == "done" and "Restarted container web" in reports[0][1]["output"]


def test_a_refusal_by_the_collector_is_reported_as_failed():
    containers = FakeContainers(container(allowed=False))
    handled, reports = run_round(command_json(), ex=executor(containers)[0])
    assert handled and containers.restarted == [] and reports[0][1]["status"] == "failed" and "watchdog.allow=true" in reports[0][1]["error"]


def test_in_monitor_only_mode_nothing_is_run_and_the_owner_is_told_why():
    containers = FakeContainers(container())
    handled, reports = run_round(command_json(), allow=False, ex=executor(containers)[0])
    assert handled and containers.inspected == [] and containers.restarted == []
    assert reports[0][1] == {"status": "failed", "error": MONITOR_ONLY}


def test_nothing_waiting_means_no_report():
    handled, reports = run_round({"command": None})
    assert not handled and reports == []


def test_the_same_command_twice_is_run_once():
    containers = FakeContainers(container())
    ex = executor(containers)[0]
    seen: deque[str] = deque(maxlen=10)
    run_round(command_json(), ex=ex, seen=seen)
    handled, reports = run_round(command_json(), ex=ex, seen=seen)
    assert handled and len(containers.restarted) == 1 and reports == []


def test_a_crashing_executor_still_leads_to_a_report_not_a_stuck_command():
    class Exploding:
        def run(self, command):
            raise RuntimeError("bug with secret path /root/x")

    reports = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=command_json())
        import json

        reports.append(json.loads(request.read()))
        return httpx.Response(200, json={})

    assert handle_one(api_with(handler), Exploding(), True, deque(maxlen=10))  # type: ignore[arg-type]
    assert reports == [{"status": "failed", "error": "The collector hit an unexpected error. Nothing more was done."}]


# ---- the poll loop

def test_the_loop_survives_a_bad_round_and_stops_when_asked():
    calls = []

    class Api:
        auth_failed = False

        def next(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("bug in one round")
            if len(calls) >= 3:
                stop.set()
            return None

    stop = threading.Event()
    run_poller(Api(), None, allow_actions=True, interval_sec=0.01, stop=stop)  # type: ignore[arg-type]
    assert len(calls) >= 3


def test_after_a_rejected_token_the_loop_waits_a_long_time(monkeypatch):
    waits = []

    class Api:
        auth_failed = True

        def next(self):
            return None

    stop = threading.Event()
    monkeypatch.setattr(stop, "wait", lambda t: (waits.append(t), stop.set())[0])
    run_poller(Api(), None, allow_actions=True, interval_sec=5, stop=stop)  # type: ignore[arg-type]
    assert waits == [60.0]


def test_a_busy_round_asks_again_at_once_for_more_work():
    answers = iter([True, True, False])
    waits = []

    class Api:
        auth_failed = False

    stop = threading.Event()
    import collector.commands as module

    original = module.handle_one
    module.handle_one = lambda *a, **k: next(answers)
    try:
        stop.wait = lambda t: (waits.append(t), stop.set())[0]  # type: ignore[method-assign]
        run_poller(Api(), None, allow_actions=True, interval_sec=5, stop=stop)  # type: ignore[arg-type]
    finally:
        module.handle_one = original
    assert waits == [5]  # it only waited once, after the queue was empty


# ---- settings

def settings(**kw):
    return Settings(collector_token="t", site_url="http://site.example", _env_file=None, **kw)


def test_actions_are_off_by_default_and_the_defaults_are_safe():
    s = settings()
    assert s.allow_actions is False and s.pm2_names == frozenset() and s.docker_url == "" and s.command_poll_sec == 5 and s.action_verify_sec == 60


def test_the_pm2_allowlist_is_read_from_a_comma_list():
    assert settings(pm2_allowlist=" api , worker,,").pm2_names == frozenset({"api", "worker"})


@pytest.mark.parametrize("bad", ["api;reboot", "-rf", "../x", "a b", "api,$(id)"])
def test_a_pm2_allowlist_with_anything_but_plain_names_is_refused_at_start(bad):
    with pytest.raises(ValidationError):
        settings(pm2_allowlist=bad)


@pytest.mark.parametrize("kw", [{"command_poll_sec": 0}, {"command_poll_sec": 999}, {"action_verify_sec": 1}, {"docker_url": "ftp://x"}, {"docker_url": "unix:///var/run/docker.sock"}])
def test_bad_numbers_and_addresses_are_refused_at_start(kw):
    with pytest.raises(ValidationError):
        settings(**kw)


def test_the_docker_address_may_be_left_empty_or_http():
    assert settings(docker_url="").docker_url == "" and settings(docker_url="http://proxy:2375/").docker_url == "http://proxy:2375"
