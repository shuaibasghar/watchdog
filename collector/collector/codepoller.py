"""Asks the API for a read of the website's code, answers it, and goes back to waiting (the same way as the approved actions).

The collector connects out only. Every few seconds it asks `GET /code-reads/next`; when the owner switched code reading on for the site
and the assistant needs a file, there is a request, which is answered by `codeaccess.answer` and sent back with
`POST /code-reads/{id}/result`. It runs in its own thread so it never delays the metrics. Off unless this server's owner turned it on
(`ALLOW_CODE_READ=true`, which the install command sets with `WD_CODE=1`).
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

import httpx

from collector import codeaccess

log = logging.getLogger(__name__)

POLL_EVERY_SEC = 3.0
REQUEST_TIMEOUT_SEC = 10.0


class CodeReadApi:
    def __init__(self, api_url: str, token: str, client: httpx.Client | None = None):
        self._url = api_url
        self._client = client or httpx.Client(timeout=REQUEST_TIMEOUT_SEC, headers={"Authorization": f"Bearer {token}", "User-Agent": "WatchDog-Collector/0.1"})

    def close(self) -> None:
        self._client.close()

    def next(self) -> dict[str, Any] | None:
        try:
            response = self._client.get(f"{self._url}/code-reads/next")
            if not response.is_success:
                return None
            item = response.json().get("request")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item.get("action") not in ("read", "list", "search"):
            return None
        return item

    def report(self, request_id: str, result: dict[str, Any]) -> bool:
        try:
            return self._client.post(f"{self._url}/code-reads/{request_id}/result", json=result).is_success
        except httpx.HTTPError:
            return False


def handle_one(api: CodeReadApi, roots: Callable[[], list[str]]) -> bool:
    """Answer one waiting request. True when there was one."""
    request = api.next()
    if request is None:
        return False
    result = codeaccess.answer(request, roots())
    if not api.report(request["id"], result):
        log.warning("could not send the answer of a code read")
    return True


def run_code_poller(api: CodeReadApi, roots: Callable[[], list[str]], stop: threading.Event, interval_sec: float = POLL_EVERY_SEC) -> None:
    while not stop.is_set():
        try:
            # Several waiting requests are answered one after the other without a pause.
            while handle_one(api, roots) and not stop.is_set():
                pass
        except Exception:  # noqa: BLE001 - one bad request must never stop the poller
            log.exception("a code read failed")
        stop.wait(interval_sec)
