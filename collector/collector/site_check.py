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

    is_up: bool
    http_status: int | None
    response_time_ms: int | None


def check_site(url: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> SiteCheck:
    """Request the site once and report whether it is up.

    Rules:
      - 2xx and 3xx: up.
      - 4xx: up. The server answered; a missing page or a login wall is not an outage. The
        status is still reported, and the rule engine decides what a 404 spike means.
      - 5xx: down. The server answered but is failing.
      - No response (timeout, connection refused, DNS failure, TLS error, redirect loop):
        down, with no status and no response time.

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
    timer = threading.Timer(max(timeout_sec, TOTAL_DEADLINE_SEC), client.close)
    timer.daemon = True
    timer.start()
    try:
        # stream() returns as soon as the headers are in; closing the response without reading the body.
        with client.stream("GET", url) as response:
            status = response.status_code
    except Exception:  # noqa: BLE001
        # HTTPError covers timeouts, refused connections, DNS and TLS failures and too many redirects; InvalidURL is a
        # malformed address; the rest (a client closed by the deadline, an odd URL that makes the encoder fail) is
        # also "no usable response". The check must never raise into the collect loop.
        return SiteCheck(is_up=False, http_status=None, response_time_ms=None)
    finally:
        timer.cancel()
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass

    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return SiteCheck(is_up=status < 500, http_status=status, response_time_ms=elapsed_ms)
