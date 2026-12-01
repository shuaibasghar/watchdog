"""get_endpoints (which API is hit, did anyone sign up) and the per-endpoint counts a sample carries."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app.tools.base import ToolContext
from app.tools.registry import run_tool
from app.traffic_store import traffic_columns

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, OTHER_TENANT, OTHER_SITE = (uuid.uuid4() for _ in range(4))


def e(method, path, requests, ok=None, c4=0, c5=0):
    return {"method": method, "path": path, "requests": requests, "ok": requests - c4 - c5 if ok is None else ok, "client_errors": c4, "server_errors": c5}


@pytest.fixture
def db():
    fake = FakeDB()
    fake.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active", "settings": {}})
    return fake


@pytest.fixture
def ctx(db):
    return ToolContext(db=db, tenant_id=TENANT, site_id=SITE, now=NOW)


def add(db, minutes_ago, endpoints, requests=100, tenant=TENANT, site=SITE):
    db.rows("metrics").append({"site_id": str(site), "tenant_id": str(tenant), "collected_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(), "requests": requests, "top_endpoints": endpoints})


def test_it_adds_up_the_endpoints_over_the_window_and_ranks_them(db, ctx):
    for i in range(4):
        add(db, i, [e("GET", "/api/items", 60, c5=5), e("POST", "/api/signup", 2), e("GET", "/", 30)])
    result = run_tool(ctx, "get_endpoints", {"minutes": 30})
    assert result.ok
    top = result.data["endpoints"][0]
    assert (top["method"], top["path"], top["requests"], top["server_errors"]) == ("GET", "/api/items", 240, 20)
    assert "/api/items" in result.summary


def test_a_sign_up_question_filters_by_word_and_method(db, ctx):
    for i in range(3):
        add(db, i, [e("GET", "/signup", 9), e("POST", "/api/signup", 2, c4=1), e("GET", "/", 80)])
    d = run_tool(ctx, "get_endpoints", {"contains": "signup", "method": "POST"}).data
    assert [(x["method"], x["path"], x["requests"], x["client_errors"]) for x in d["endpoints"]] == [("POST", "/api/signup", 6, 3)]
    assert d["filter"] == {"contains": "signup", "method": "POST"}


def test_nothing_matching_says_so_and_does_not_invent(db, ctx):
    add(db, 1, [e("GET", "/", 50)])
    result = run_tool(ctx, "get_endpoints", {"contains": "signup"})
    assert result.ok and result.data["endpoints"] == [] and "Nothing matched" in result.data["note"]


def test_without_endpoint_counts_it_says_so(db, ctx):
    db.rows("metrics").append({"site_id": str(SITE), "tenant_id": str(TENANT), "collected_at": NOW.isoformat(), "requests": 10})
    result = run_tool(ctx, "get_endpoints", {})
    assert result.ok and result.data["samples"] == 0 and "install command" in result.data["note"]


def test_another_site_is_never_counted_and_bad_arguments_are_refused(db, ctx):
    add(db, 1, [e("GET", "/secret", 99)], tenant=OTHER_TENANT, site=OTHER_SITE)
    assert run_tool(ctx, "get_endpoints", {}).data["samples"] == 0
    for bad in ({"contains": "a b; drop"}, {"method": "TRACE"}, {"limit": 99}, {"site_id": str(OTHER_SITE)}):
        assert not run_tool(ctx, "get_endpoints", bad).ok


# ---- what is stored from a sample

GOOD = {"requests": 120, "seconds": 30, "top_path": "/x", "top_path_requests": 100}


def test_good_endpoints_are_stored_and_the_query_string_is_removed():
    cols = traffic_columns({**GOOD, "endpoints": [e("POST", "/signup?token=abcdef1234567890abcdef", 5)]})
    assert cols["top_endpoints"][0]["path"] == "/signup" and cols["top_endpoints"][0]["requests"] == 5


@pytest.mark.parametrize("bad", [
    "x", [], [e("post", "/a", 1)], [e("GET", "/a", 500)], [{"method": "GET", "path": "/a", "requests": 5, "ok": 9}], [e("GET", "/a", 1)] * 2, [{"method": "GET"}],
])
def test_a_bad_endpoint_list_is_dropped_but_the_counts_stay(bad):
    cols = traffic_columns({**GOOD, "endpoints": bad})
    assert "top_endpoints" not in cols and cols["requests"] == 120
