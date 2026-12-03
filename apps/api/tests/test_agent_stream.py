"""POST /agent/ask/stream: the same answer as /agent/ask, but the steps arrive as they happen."""

import json

import pytest
from app import agent_api
from app.agent.llm import LLMError
from app.deps import CurrentUser, get_current_user
from app.main import app
from fastapi.testclient import TestClient

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.test_agent_api import OTHER_SITE, OTHER_TENANT, SITE, TENANT, USER, add_down_status, add_run, add_site
from tests.fakes import FakeDB


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(agent_api, "get_supabase", lambda: fake)
    return fake


@pytest.fixture
def llm():
    return ScriptedLLM(plans=[tool_call("get_status"), final()], ranking=diagnosis(("container_crash", 0.9, ["E1"])), reply="The app crashed [E1].")


@pytest.fixture
def client(db, llm):
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    app.dependency_overrides[agent_api.get_llm] = lambda: llm
    yield TestClient(app)
    app.dependency_overrides.clear()


def events(response):
    """The server-sent events of a response as (name, data) pairs."""
    out, name = [], None
    for line in response.text.splitlines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and name:
            out.append((name, json.loads(line.split(":", 1)[1].strip())))
            name = None
    return out


def stream(client, question="Why is my site down?", **extra):
    return client.post("/agent/ask/stream", json={"question": question, **extra})


def test_the_steps_come_first_in_order_and_the_whole_answer_last(client, db):
    add_site(db)
    add_down_status(db)
    r = stream(client)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    got = events(r)
    names = [n for n, _ in got]
    assert names[-1] == "done" and names.count("done") == 1 and set(names[:-1]) == {"step"} and len(names) >= 4
    steps = [d for n, d in got if n == "step"]
    assert [s["index"] for s in steps] == list(range(1, len(steps) + 1))
    assert {"intent", "tool", "rank", "gate", "reply"} <= {s["type"] for s in steps}


def test_the_last_event_is_exactly_what_the_plain_endpoint_gives(client, db, llm):
    add_site(db)
    add_down_status(db)
    plain = client.post("/agent/ask", json={"question": "Why is my site down?"}).json()
    llm.calls.clear()
    done = dict(events(stream(client))[-1][1])
    # Different runs have different ids and timings; everything else is the same answer.
    for body in (plain, done):
        body.pop("run_id")
        for s in body["steps"]:
            s.pop("duration_ms")
    assert done == plain


def test_the_steps_that_were_streamed_are_the_steps_in_the_final_answer(client, db):
    add_site(db)
    add_down_status(db)
    got = events(stream(client))
    streamed = [d for n, d in got if n == "step"]
    assert streamed == got[-1][1]["steps"]


def test_a_step_never_carries_raw_tool_data_or_arguments(client, db):
    add_site(db)
    add_down_status(db)
    for n, d in events(stream(client)):
        if n == "step":
            assert set(d) == {"index", "type", "summary", "tool", "duration_ms"}
            assert "args" not in d and "data" not in d


def test_the_run_is_recorded_like_any_other_with_its_steps(client, db):
    add_site(db)
    add_down_status(db)
    stream(client)
    (run,) = db.rows("agent_runs")
    assert run["channel"] == "web" and run["status"] == "completed" and run["tenant_id"] == str(TENANT)
    assert len(db.rows("agent_steps")) >= 4


def test_a_site_that_is_not_yours_is_refused_before_a_stream_opens(client, db):
    add_site(db, OTHER_SITE, OTHER_TENANT)
    r = stream(client, site_id=str(OTHER_SITE))
    assert r.status_code == 404 and "text/event-stream" not in r.headers["content-type"]
    assert db.rows("agent_runs") == []


def test_the_limits_are_checked_before_a_stream_opens(client, db, monkeypatch):
    from app.agent import limits

    monkeypatch.setattr(limits, "default_quota", lambda: limits.Quota(per_minute=6))  # limits are off by default; switched on as the env would
    add_site(db)
    for _ in range(12):
        add_run(db, age={"seconds": 10})
    r = stream(client)
    assert r.status_code == 429 and "Retry-After" in r.headers and "text/event-stream" not in r.headers["content-type"]
    assert len(db.rows("agent_runs")) == 12  # nothing new was started


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "x", "extra": 1}, {"question": 5}, {"question": "x" * 5000}, {"question": "ok", "site_id": "not-a-uuid"}])
def test_a_bad_request_is_refused_with_422_like_the_plain_endpoint(client, db, body):
    add_site(db)
    assert client.post("/agent/ask/stream", json=body).status_code == 422


def test_no_login_no_stream():
    app.dependency_overrides.clear()
    assert TestClient(app).post("/agent/ask/stream", json={"question": "hi"}).status_code in (401, 403)


def test_a_model_that_fails_still_ends_the_stream_with_a_done_event_that_says_so(client, db, llm):
    add_site(db)
    add_down_status(db)
    llm.plans = [LLMError("model down")]
    got = events(stream(client))
    assert got[-1][0] == "done" and got[-1][1]["outcome"] in ("error", "unsure", "report_limit")
    assert all(n == "step" for n, _ in got[:-1])


def test_a_crash_inside_the_run_ends_the_stream_with_an_error_event_and_leaks_nothing(client, db, monkeypatch):
    add_site(db)

    def boom(*a, **kw):
        raise RuntimeError("secret internal detail sk-abcdefghijklmnopqrstuvwxyz")

    monkeypatch.setattr(agent_api, "_run", boom)
    r = stream(client)
    got = events(r)
    assert got == [("error", {"message": "The assistant could not answer just now."})]
    assert "sk-abcdef" not in r.text and "RuntimeError" not in r.text


def test_a_listener_that_fails_never_breaks_the_run(db):
    from app.agent.graph import run_agent
    from app.tools.base import ToolContext

    add_site(db)
    add_down_status(db)

    def broken(step):
        raise RuntimeError("listener bug")

    llm = ScriptedLLM(plans=[tool_call("get_status"), final()], ranking=diagnosis(("container_crash", 0.9, ["E1"])), reply="ok")
    result = run_agent("Why down?", ToolContext(db=db, tenant_id=TENANT, site_id=SITE), llm, on_step=broken)
    assert result.outcome in ("answered", "unsure") and len(result.steps) >= 4


def test_two_streams_in_a_row_do_not_share_steps(client, db):
    add_site(db)
    add_down_status(db)
    first, second = events(stream(client)), events(stream(client))
    assert [d["index"] for n, d in first if n == "step"][0] == 1 and [d["index"] for n, d in second if n == "step"][0] == 1
    assert len([1 for n, _ in second if n == "done"]) == 1
