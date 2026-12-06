import logging
from collections import deque
from dataclasses import asdict
from datetime import datetime
from enum import Enum

import httpx

from collector.metrics import SystemMetrics
from collector.services import ServiceStatus
from collector.site_check import SiteCheck

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_SEC = 10.0
# Samples kept while the API is unreachable: about an hour at the default 30 s interval.
# When full, the oldest is dropped, so memory use stays bounded.
MAX_BUFFERED_SAMPLES = 120


class Outcome(Enum):
    SENT = "sent"        # the API stored it
    DROPPED = "dropped"  # the API refused it and resending cannot help
    RETRY = "retry"      # temporary failure; keep the sample and try again


def build_payload(
    collected_at: datetime, metrics: SystemMetrics, check: SiteCheck, services: list[ServiceStatus] | None = None, logs: list[dict] | None = None,
    traffic: dict | None = None, ssl_days_left: int | None = None, environment: dict | None = None, updates: dict | None = None,
    libraries: dict | None = None, runbooks: dict | None = None,
) -> dict:
    """Body for POST /ingest. Field names match the API's MetricsIn schema.

    `services` is left out when the containers could not be read, so the API keeps what it knew.
    `logs` is left out when there is nothing to report."""
    payload = {"collected_at": collected_at.isoformat(), **asdict(metrics), **asdict(check)}
    if services is not None:
        payload["services"] = [asdict(s) for s in services]
    if logs:
        payload["logs"] = logs
    if traffic:
        payload["traffic"] = traffic
    if environment:
        payload["environment"] = environment
    if updates:
        payload["updates"] = updates
    if libraries:
        payload["libraries"] = libraries
    if runbooks:
        payload["runbooks"] = runbooks
    if ssl_days_left is not None:
        payload["ssl_days_left"] = ssl_days_left
    return payload


class Sender:
    """Sends samples to the API and holds on to the ones that could not be delivered."""

    def __init__(self, api_url: str, token: str, client: httpx.Client | None = None) -> None:
        self._url = f"{api_url}/ingest"
        self._buffer: deque[dict] = deque(maxlen=MAX_BUFFERED_SAMPLES)
        # True while the owner has paused this collector in the dashboard: the API answers but stores nothing.
        self.paused = False
        # The token only ever goes in this header. It is never logged.
        self._client = client or httpx.Client(
            timeout=REQUEST_TIMEOUT_SEC,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "WatchDog-Collector/0.1"},
        )

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def send(self, payload: dict) -> None:
        """Queue a sample and deliver everything that is waiting, oldest first."""
        if len(self._buffer) == self._buffer.maxlen:
            log.warning("buffer full, dropping the oldest unsent sample")
        self._buffer.append(payload)
        self._flush()

    def close(self) -> None:
        self._client.close()

    def _flush(self) -> None:
        while self._buffer:
            outcome = self._post(self._buffer[0])
            if outcome is Outcome.RETRY:
                log.warning("API not reachable, %d sample(s) waiting", len(self._buffer))
                return  # keep order: do not skip ahead of the failed sample
            self._buffer.popleft()

    def _note_pause(self, response: httpx.Response) -> None:
        try:
            paused = response.json().get("status") == "paused"
        except Exception:  # noqa: BLE001 - an odd body is not a pause
            paused = False
        if paused and not self.paused:
            log.warning("paused by the owner in the dashboard: nothing is stored until it is resumed")
        elif self.paused and not paused:
            log.info("resumed by the owner: sending samples again")
        self.paused = paused

    def _post(self, payload: dict) -> Outcome:
        try:
            response = self._client.post(self._url, json=payload)
        except httpx.HTTPError as exc:
            # Timeout, connection refused, DNS failure, TLS error: the API may come back.
            log.warning("could not reach the API: %s", type(exc).__name__)
            return Outcome.RETRY

        code = response.status_code
        if response.is_success:
            self._note_pause(response)
            return Outcome.SENT
        if code == 429 or code >= 500:
            return Outcome.RETRY
        if code in (401, 403):
            # A wrong, revoked or suspended token. Resending the same sample cannot fix it.
            log.error("API rejected the collector token (HTTP %d). Check COLLECTOR_TOKEN.", code)
            return Outcome.DROPPED
        # Other 4xx (for example 422): the sample itself is refused and would be refused again.
        log.error("API refused a sample (HTTP %d): %s", code, response.text[:200])
        return Outcome.DROPPED
