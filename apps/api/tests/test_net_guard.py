"""The SSRF guard: nothing private is ever fetched, however the name or the redirects try to get there."""

import httpx
import pytest
from app.net_guard import MAX_BYTES, UnsafeAddress, fetch_json, is_public_ip, public_addresses

PUBLIC = "93.184.216.34"


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1", "127.1.2.3", "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "169.254.0.1",
        "100.64.0.1", "0.0.0.0", "255.255.255.255", "224.0.0.1", "192.0.0.1", "198.18.0.1", "240.0.0.1", "192.0.2.1",
        "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "fd12:3456::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
        "::ffff:169.254.169.254", "64:ff9b::7f00:1", "2002:7f00:1::1", "2002:a9fe:a9fe::1", "not an ip", "", "999.1.1.1", "1.2.3",
    ],
)
def test_private_reserved_and_odd_addresses_are_refused(ip):
    assert is_public_ip(ip) is False


@pytest.mark.parametrize("ip", [PUBLIC, "8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "2001:4860:4860::8888", "::ffff:8.8.8.8"])
def test_public_addresses_are_allowed(ip):
    assert is_public_ip(ip) is True


def resolver_for(*answers):
    return lambda host: list(answers)


def test_a_name_with_only_public_answers_is_allowed():
    assert public_addresses("example.com", resolver_for(PUBLIC, "8.8.8.8")) == [PUBLIC, "8.8.8.8"]


def test_one_private_answer_among_public_ones_refuses_the_name():
    with pytest.raises(UnsafeAddress):
        public_addresses("example.com", resolver_for(PUBLIC, "10.0.0.5"))


@pytest.mark.parametrize("host", ["", " ", "x" * 300])
def test_an_empty_or_huge_host_is_refused(host):
    with pytest.raises(UnsafeAddress):
        public_addresses(host, resolver_for(PUBLIC))


def test_a_name_that_does_not_resolve_is_refused():
    with pytest.raises(UnsafeAddress):
        public_addresses("nothing.example", resolver_for())


@pytest.mark.parametrize("literal", ["127.0.0.1", "[::1]", "169.254.169.254", "10.1.2.3", "0x7f.1", "2130706433"])
def test_an_address_written_as_the_host_is_judged_without_asking_dns(literal):
    def never(host):
        raise AssertionError("DNS must not be asked for a literal")

    if literal in ("0x7f.1", "2130706433"):
        # Not an IP literal for Python: it goes to the resolver, which here says private. Both ends refuse it.
        with pytest.raises(UnsafeAddress):
            public_addresses(literal, resolver_for("127.0.0.1"))
    else:
        with pytest.raises(UnsafeAddress):
            public_addresses(literal, never)


def test_a_public_literal_is_allowed_without_dns():
    assert public_addresses(PUBLIC, lambda host: (_ for _ in ()).throw(AssertionError("no DNS"))) == [PUBLIC]


def test_a_trailing_dot_and_capitals_do_not_change_the_answer():
    seen = []
    public_addresses("Example.COM.", lambda h: seen.append(h) or [PUBLIC])
    assert seen == ["example.com"]


# ---- fetching

def serve(handler):
    seen = []

    def wrapped(request: httpx.Request):
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped), seen


def ok_json(request):
    return httpx.Response(200, json={"ok": True})


def test_the_connection_goes_to_the_checked_address_and_keeps_the_name():
    transport, seen = serve(ok_json)
    status, body = fetch_json("https://rdap.example/domain/shop.com?x=1", resolver=resolver_for(PUBLIC), transport=transport)
    assert (status, body) == (200, {"ok": True})
    request = seen[0]
    assert request.url.host == PUBLIC and request.url.path == "/domain/shop.com" and request.url.query == b"x=1"
    assert request.headers["host"] == "rdap.example" and request.extensions["sni_hostname"] == "rdap.example"


def test_an_ipv6_address_is_written_in_brackets():
    transport, seen = serve(ok_json)
    fetch_json("https://rdap.example/", resolver=resolver_for("2606:4700:4700::1111"), transport=transport)
    assert seen[0].url.host == "2606:4700:4700::1111"


@pytest.mark.parametrize(
    "url",
    [
        "http://rdap.example/", "ftp://rdap.example/", "file:///etc/passwd", "gopher://rdap.example/", "//rdap.example/", "rdap.example",
        "https://user@rdap.example/", "https://user:pw@rdap.example/", "https://rdap.example:8443/", "https://rdap.example:80/",
        "https://", "https://[::1", "https://127.0.0.1/", "https://[::1]/", "https://169.254.169.254/latest/meta-data/", "",
    ],
)
def test_addresses_that_must_not_be_fetched_never_reach_the_network(url):
    transport, seen = serve(ok_json)
    with pytest.raises(UnsafeAddress):
        fetch_json(url, resolver=resolver_for(PUBLIC), transport=transport)
    assert seen == []


def test_a_name_that_points_inside_is_refused_before_connecting():
    transport, seen = serve(ok_json)
    with pytest.raises(UnsafeAddress):
        fetch_json("https://rdap.example/", resolver=resolver_for("169.254.169.254"), transport=transport)
    assert seen == []


def test_a_redirect_to_a_private_address_is_refused_and_not_followed():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://internal.example/admin"})

    answers = {"rdap.example": [PUBLIC], "internal.example": ["10.0.0.9"]}
    transport, seen = serve(handler)
    with pytest.raises(UnsafeAddress):
        fetch_json("https://rdap.example/", resolver=lambda h: answers[h], transport=transport)
    assert len(seen) == 1  # the second request was never made


@pytest.mark.parametrize("location", ["http://rdap.example/x", "https://127.0.0.1/", "https://rdap.example:8080/", "file:///etc/passwd"])
def test_a_redirect_to_a_forbidden_kind_of_address_is_refused(location):
    transport, seen = serve(lambda r: httpx.Response(301, headers={"location": location}))
    with pytest.raises(UnsafeAddress):
        fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport)
    assert len(seen) == 1


def test_a_relative_redirect_to_a_public_address_is_followed_and_checked_again():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(302, headers={"location": "/final"}) if request.url.path == "/start" else httpx.Response(200, json=[1])

    resolved = []
    transport, _ = serve(handler)
    status, body = fetch_json("https://rdap.example/start", resolver=lambda h: resolved.append(h) or [PUBLIC], transport=transport)
    assert (status, body) == (200, [1]) and calls == ["/start", "/final"] and resolved == ["rdap.example", "rdap.example"]


def test_a_redirect_loop_stops():
    transport, seen = serve(lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(UnsafeAddress, match="redirects"):
        fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport)
    assert len(seen) == 4


def test_a_big_reply_gives_no_body_not_a_cut_one():
    transport, _ = serve(lambda r: httpx.Response(200, content=b"[" + b"1," * MAX_BYTES + b"1]"))
    assert fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport) == (200, None)


@pytest.mark.parametrize("content", [b"", b"not json", b"<html>", b"{"])
def test_a_reply_that_is_not_json_gives_none(content):
    transport, _ = serve(lambda r: httpx.Response(200, content=content))
    assert fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport) == (200, None)


def test_the_status_of_an_error_reply_is_returned():
    transport, _ = serve(lambda r: httpx.Response(404, json={"errorCode": 404}))
    assert fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport)[0] == 404


def test_a_slow_reply_is_cut_by_the_deadline():
    ticks = iter([0.0, 0.0, 100.0, 200.0, 300.0])
    transport, _ = serve(lambda r: httpx.Response(200, content=b"[1]"))
    assert fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport, clock=lambda: next(ticks)) == (200, None)


def test_proxy_variables_are_not_used(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    transport, seen = serve(ok_json)
    assert fetch_json("https://rdap.example/", resolver=resolver_for(PUBLIC), transport=transport)[0] == 200 and len(seen) == 1
