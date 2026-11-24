import socket
import ssl
import threading
import time
from dataclasses import dataclass

import httpx

DEFAULT_TIMEOUT_SEC = 10.0
TOTAL_DEADLINE_SEC = 20.0  # the whole check, redirects included; httpx timeouts are per step
MAX_REDIRECTS = 5
USER_AGENT = "WatchDog-Collector/0.1"


@dataclass(frozen=True)
class SiteCheck:
    """Result of one availability check. Fields are None when there was no HTTP response."""

    # None means "could not check": the address is not usable, which is the collector's own configuration problem and
    # says nothing about the site. It must not open a site_down incident.
    is_up: bool | None
    http_status: int | None
    response_time_ms: int | None
    # Why there was no response: timeout, dns, refused, tls, redirects, deadline, bad_url or other. None when the
    # site answered.
    error_kind: str | None = None


def classify_error(exc: BaseException, deadline_hit: bool = False) -> str:
    """A short, fixed label for a failed check. Never the exception text: that can carry the address."""
    if deadline_hit:
        return "deadline"
    if isinstance(exc, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return "bad_url"
    if isinstance(exc, httpx.TooManyRedirects):
        return "redirects"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    seen: set[int] = set()
    cause: BaseException | None = exc
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, socket.gaierror):
            return "dns"
        if isinstance(cause, ConnectionRefusedError):
            return "refused"
        if isinstance(cause, ssl.SSLError):
            return "tls"
        if isinstance(cause, TimeoutError):
            return "timeout"
        cause = cause.__cause__ or cause.__context__
    return "other"


def check_site(url: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> SiteCheck:
    """Request the site once and report whether it is up.

    Rules:
      - 2xx and 3xx: up.
      - 4xx: up. The server answered; a missing page or a login wall is not an outage. The
        status is still reported, and the rule engine decides what a 404 spike means.
      - 5xx: down. The server answered but is failing.
      - No response (timeout, connection refused, DNS failure, TLS error, redirect loop):
        down, with no status and no response time, and an error_kind saying which.
      - An address that cannot be requested at all (bad_url): unknown (is_up None). That is a
        configuration mistake on this machine, not an outage of the site.

    response_time_ms is the time until the response headers arrive, redirects included. The
    body is not downloaded, so a huge page cannot slow the check down. The timeout stops one
    hung site from blocking the whole collect loop.
    """
    started = time.perf_counter()
    # trust_env=False: proxy variables (HTTP_PROXY, ALL_PROXY) and netrc must not change where the check goes or
    # what it sends; the check has to see the site the way a visitor on this machine does.
    client = httpx.Client(
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        timeout=timeout_sec,
        headers={"User-Agent": USER_AGENT},
        trust_env=False,
    )
    # httpx times out each step (connect, each read) on its own, so a server that sends one byte at a time, or a chain
    # of redirects that each take nearly the full timeout, could hold the collect loop for minutes. A timer closes the
    # client when the whole check has had its time.
    deadline_hit = threading.Event()

    def stop() -> None:
        deadline_hit.set()
        client.close()

    timer = threading.Timer(max(timeout_sec, TOTAL_DEADLINE_SEC), stop)
    timer.daemon = True
    timer.start()
    try:
        # stream() returns as soon as the headers are in; closing the response without reading the body.
        with client.stream("GET", url) as response:
            status = response.status_code
    except Exception as exc:  # noqa: BLE001
        # HTTPError covers timeouts, refused connections, DNS and TLS failures and too many redirects; InvalidURL is a
        # malformed address; the rest (a client closed by the deadline, an odd URL that makes the encoder fail) is
        # also "no usable response". The check must never raise into the collect loop.
        kind = classify_error(exc, deadline_hit.is_set())
        return SiteCheck(is_up=None if kind == "bad_url" else False, http_status=None, response_time_ms=None, error_kind=kind)
    finally:
        timer.cancel()
        try:
            client.close()
        except Exception as exc:  # noqa: BLE001
            pass

    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return SiteCheck(is_up=status < 500, http_status=status, response_time_ms=elapsed_ms)
