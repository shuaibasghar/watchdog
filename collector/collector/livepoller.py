"""Asks the API for a live read (see probes.py), answers it, and goes back to waiting. Like the code reads, but for named probes.

The collector connects out only: `GET /live-reads/next` every couple of seconds, `POST /live-reads/{id}/result` with the answer.
It runs in its own thread so a slow read (Docker stats, du) never delays the metrics.
"""

import logging
import threading
from typing import Any

import httpx

from collector import probes

log = logging.getLogger(__name__)

POLL_EVERY_SEC = 2.0
REQUEST_TIMEOUT_SEC = 10.0


class LiveReadApi:
    def __init__(self, api_url: str, token: str, client: httpx.Client | None = None):
        self._url = api_url
        self._client = client or httpx.Client(timeout=REQUEST_TIMEOUT_SEC, headers={"Authorization": f"Bearer {token}", "User-Agent": "WatchDog-Collector/0.1"})

    def close(self) -> None:
        self._client.close()

    def next(self) -> dict[str, Any] | None:
        try:
            response = self._client.get(f"{self._url}/live-reads/next", params={"probes": ",".join(sorted(probes.PROBES))})
            if not response.is_success:
                return None
            item = response.json().get("request")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("probe"), str):
            return None
        return item

    def report(self, request_id: str, result: dict[str, Any]) -> bool:
        try:
            return self._client.post(f"{self._url}/live-reads/{request_id}/result", json=result).is_success
        except httpx.HTTPError:
            return False


def handle_one(api: LiveReadApi, host: probes.Host) -> bool:
    """Answer one waiting request. True when there was one."""
    request = api.next()
    if request is None:
        return False
    result = probes.answer(request, host)
    if not api.report(request["id"], result):
        log.warning("could not send the answer of a live read")
    return True


def run_live_poller(api: LiveReadApi, host: probes.Host, stop: threading.Event, interval_sec: float = POLL_EVERY_SEC) -> None:
    while not stop.is_set():
        try:
            while handle_one(api, host) and not stop.is_set():
                pass
        except Exception:  # noqa: BLE001 - one bad request must never stop the poller
            log.exception("a live read failed")
        stop.wait(interval_sec)
