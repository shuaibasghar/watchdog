"""'Scan now': a look at a verified site from outside, with outbound requests held tight."""

import uuid

import httpx
import pytest
from app import scan_api
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.net_guard import NameNotResolved, Probe, UnsafeAddress, probe
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
A, B, PENDING, OTHER = (uuid.uuid4() for _ in range(4))


@pytest.fixture
def world(monkeypatch):
    db = FakeDB()
    for sid, tenant, status, host in ((A, TENANT, "active", "a.example.com"), (B, TENANT, "active", "b.example.com"), (PENDING, TENANT, "pending_verification", "p.example.com"), (OTHER, OTHER_TENANT, "active", "other.example.com")):
        db.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "name": host.split(".")[0].upper(), "hostname": host, "status": status})
    monkeypatch.setattr(scan_api, "get_supabase", lambda: db)
    scan_api.limiter = scan_api.ScanLimiter()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    calls = []
    answers = {}

    def fake_probe(url, **kw):
        calls.append((url, kw))
        host = url.split("//")[1].split("/")[0]
        result = answers.get((url.split(":")[0], host), answers.get(host, Probe(200, 120, None)))
        return result

    monkeypatch.setattr(scan_api, "probe", fake_probe)
    yield TestClient(app), calls, answers
    app.dependency_overrides.clear()


def test_a_scan_reports_how_the_site_answered_and_where_it_was_looked_at_from(world):
    client, calls, _ = world
    r = client.post(f"/sites/{A}/scan")
    assert r.status_code == 200
    body = r.json()
    assert (body["site_id"], body["site_name"], body["status"], body["http_status"], body["response_ms"], body["error_kind"]) == (str(A), "A", "up", 200, 120, None)
    assert body["checked_from"] == "api" and body["scheme"] == "https" and body["checked_at"]
    assert [c[0] for c in calls] == ["https://a.example.com/"]


@pytest.mark.parametrize(
    "probe_result,expected",
    [
        (Probe(200, 100, None), "up"), (Probe(404, 100, None), "up"), (Probe(301, 100, None), "up"), (Probe(200, 1499, None), "up"),
        (Probe(200, 1500, None), "degraded"), (Probe(200, 9000, None), "degraded"), (Probe(500, 50, None), "down"), (Probe(503, 50, None), "down"),
        (Probe(None, None, "timeout"), "down"), (Probe(None, None, "dns"), "down"), (Probe(None, None, "refused"), "down"), (Probe(None, None, "tls"), "down"),
        (Probe(None, None, "blocked"), "unknown"),
    ],
)
def test_the_status_is_up_degraded_down_or_unknown_never_a_guess(world, probe_result, expected):
    client, _, answers = world
    answers["a.example.com"] = probe_result
    assert client.post(f"/sites/{A}/scan").json()["status"] == expected


def test_a_site_with_no_certificate_is_tried_on_plain_http_and_the_scheme_is_said(world):
    client, calls, answers = world
    answers[("https", "a.example.com")] = Probe(None, None, "tls")
    answers[("http", "a.example.com")] = Probe(200, 80, None)
    body = client.post(f"/sites/{A}/scan").json()
    assert body["status"] == "up" and body["scheme"] == "http"
    assert [c[0] for c in calls] == ["https://a.example.com/", "http://a.example.com/"] and calls[1][1] == {"allow_http": True}


def test_http_is_not_tried_after_an_answer_or_after_a_timeout_or_a_dead_name(world):
    client, calls, answers = world
    for kind in ("timeout", "dns", "blocked", None):
        calls.clear()
        scan_api.limiter = scan_api.ScanLimiter()
        answers["a.example.com"] = Probe(None, None, kind) if kind else Probe(500, 5, None)
        client.post(f"/sites/{A}/scan")
        assert [c[0] for c in calls] == ["https://a.example.com/"], kind


def test_http_failing_too_reports_the_first_problem_not_the_second(world):
    client, _, answers = world
    answers[("https", "a.example.com")] = Probe(None, None, "tls")
    answers[("http", "a.example.com")] = Probe(None, None, "refused")
    body = client.post(f"/sites/{A}/scan").json()
    assert body["status"] == "down" and body["error_kind"] == "tls" and body["scheme"] == "https"


def test_only_the_host_name_of_a_verified_site_is_ever_requested(world):
    client, calls, _ = world
    client.post(f"/sites/{A}/scan", json={"url": "http://169.254.169.254/latest/meta-data", "host": "evil.example"})
    client.post("/sites/scan", json={"url": "http://127.0.0.1:8000"})
    assert {c[0] for c in calls} <= {"https://a.example.com/", "https://b.example.com/"}


def test_another_accounts_site_and_a_missing_one_are_404_and_nothing_is_requested(world):
    client, calls, _ = world
    assert client.post(f"/sites/{OTHER}/scan").status_code == 404
    assert client.post(f"/sites/{uuid.uuid4()}/scan").status_code == 404
    assert calls == []


def test_a_site_that_is_not_verified_is_not_scanned(world):
    client, calls, _ = world
    r = client.post(f"/sites/{PENDING}/scan")
    assert r.status_code == 409 and "Verify" in r.json()["detail"] and calls == []


def test_a_bad_site_id_is_422_and_no_login_is_refused(world):
    client, _, _ = world
    assert client.post("/sites/not-a-uuid/scan").status_code == 422
    app.dependency_overrides.clear()
    assert client.post(f"/sites/{A}/scan").status_code in (401, 403)


def test_scan_all_looks_at_every_verified_site_of_the_account_and_nothing_else(world):
    client, calls, answers = world
    answers["b.example.com"] = Probe(500, 30, None)
    r = client.post("/sites/scan")
    assert r.status_code == 200
    results = {x["site_id"]: x["status"] for x in r.json()["results"]}
    assert results == {str(A): "up", str(B): "down"}
    assert {c[0] for c in calls} == {"https://a.example.com/", "https://b.example.com/"}


def test_scan_all_with_nothing_verified_says_so(world, monkeypatch):
    client, calls, _ = world
    db = scan_api.get_supabase()
    for row in db.rows("sites"):
        row["status"] = "pending_verification"
    r = client.post("/sites/scan")
    assert r.status_code == 409 and calls == []


# ---- the limits

def test_the_same_site_cannot_be_scanned_again_within_ten_seconds(world):
    client, calls, _ = world
    assert client.post(f"/sites/{A}/scan").status_code == 200
    r = client.post(f"/sites/{A}/scan")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and len(calls) == 1
    assert client.post(f"/sites/{B}/scan").status_code == 200  # another site is not held back


def test_the_limiter_lets_a_site_go_again_after_ten_seconds_and_an_account_30_times_an_hour():
    t = [0.0]
    limiter = scan_api.ScanLimiter(lambda: t[0])
    assert limiter.check("t", ["s"]) == 0 and limiter.check("t", ["s"]) > 0
    t[0] = 10.0
    assert limiter.check("t", ["s"]) == 0
    for i in range(28):
        t[0] += 11
        assert limiter.check("t", [f"x{i}"]) == 0, i  # 30 so far
    t[0] += 11
    wait = limiter.check("t", ["more"])
    assert wait > 0 and wait <= 3600 + 1
    t[0] += 3600
    assert limiter.check("t", ["more"]) == 0


def test_a_refused_scan_is_not_counted_and_a_scan_of_many_counts_each_site():
    t = [0.0]
    limiter = scan_api.ScanLimiter(lambda: t[0])
    assert limiter.check("t", ["a", "b", "c"]) == 0
    assert limiter.check("t", ["a"]) > 0 and limiter.check("t", ["a"]) > 0  # refused twice: still just three counted
    t[0] = 11
    assert limiter.check("t", [f"s{i}" for i in range(27)]) == 0  # 3 + 27 = 30
    assert limiter.check("t", ["z"]) > 0


def test_the_limits_are_per_account(world):
    scan_api.limiter = scan_api.ScanLimiter()
    t = scan_api.limiter
    assert t.check("one", ["s"]) == 0 and t.check("two", ["s2"]) == 0


# ---- the probe itself (the real one, on a fake network)

def handler_for(status=200, redirect=None, error=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if error:
            raise error
        if redirect and request.url.path == "/":
            return httpx.Response(302, headers={"location": redirect})
        return httpx.Response(status)
    return handler


def run(url="https://shop.example.com/", resolver=lambda h: ["93.184.216.34"], handler=None, **kw):
    return probe(url, resolver=resolver, transport=httpx.MockTransport(handler or handler_for()), **kw)


def test_the_probe_gives_the_status_and_a_time_and_does_not_read_the_body():
    r = run()
    assert (r.status, r.error_kind) == (200, None) and r.elapsed_ms is not None and r.elapsed_ms >= 0


@pytest.mark.parametrize("error,kind", [(httpx.ConnectTimeout("x"), "timeout"), (httpx.ReadTimeout("x"), "timeout"), (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] bad"), "tls"), (httpx.ConnectError("connection refused"), "refused"), (httpx.ReadError("reset"), "other")])
def test_network_problems_become_a_fixed_word_never_the_error_text(error, kind):
    r = run(handler=handler_for(error=error))
    assert (r.status, r.error_kind) == (None, kind)


def test_a_name_that_does_not_resolve_is_dns_and_one_that_points_inside_is_blocked():
    def nothing(host):
        raise NameNotResolved("no")

    assert run(resolver=nothing).error_kind == "dns"
    assert run(resolver=lambda h: ["10.0.0.5"]).error_kind == "blocked"
    assert run(resolver=lambda h: ["169.254.169.254"]).error_kind == "blocked"
    assert run(resolver=lambda h: ["93.184.216.34", "127.0.0.1"]).error_kind == "blocked"
    assert isinstance(NameNotResolved("x"), UnsafeAddress)


def test_a_redirect_to_a_private_address_is_blocked_and_one_to_a_public_one_is_followed():
    answers = {"shop.example.com": ["93.184.216.34"], "inside.example.com": ["10.0.0.9"], "cdn.example.com": ["93.184.216.35"]}
    assert run(resolver=lambda h: answers[h], handler=handler_for(redirect="https://inside.example.com/x")).error_kind == "blocked"
    assert run(resolver=lambda h: answers[h], handler=handler_for(redirect="https://cdn.example.com/ok", status=204)).status == 204


def test_a_redirect_loop_ends_with_a_word_not_a_hang():
    assert run(handler=lambda r: httpx.Response(302, headers={"location": "/"})).error_kind == "redirects"


def test_plain_http_is_refused_unless_the_caller_asks_for_it_and_then_only_on_port_80():
    assert run("http://shop.example.com/").error_kind == "blocked"
    assert run("http://shop.example.com/", allow_http=True).status == 200
    assert run("http://shop.example.com:8080/", allow_http=True).error_kind == "blocked"
    assert run("https://shop.example.com:8443/").error_kind == "blocked"
    assert run("ftp://shop.example.com/", allow_http=True).error_kind == "blocked"


def test_the_connection_goes_to_the_checked_address_and_keeps_the_name():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"]))
        return httpx.Response(200)

    run(handler=handler)
    assert seen == [("93.184.216.34", "shop.example.com")]
