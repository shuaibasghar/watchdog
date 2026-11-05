import time
from dataclasses import dataclass

import httpx

DEFAULT_TIMEOUT_SEC = 10.0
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
    try:
        with httpx.Client(
            follow_redirects=True,
            max_redirects=MAX_REDIRECTS,
            timeout=timeout_sec,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            # stream() returns as soon as the headers are in; leaving the block closes the
            # connection without reading the body.
            with client.stream("GET", url) as response:
                status = response.status_code
    except (httpx.HTTPError, httpx.InvalidURL):
        # HTTPError covers timeouts, refused connections, DNS and TLS failures, and too many
        # redirects. InvalidURL is a malformed address. Either way, no usable response.
        return SiteCheck(is_up=False, http_status=None, response_time_ms=None)

    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return SiteCheck(is_up=status < 500, http_status=status, response_time_ms=elapsed_ms)
