"""Asks the API for approved actions, runs them, and reports how it went.

The collector connects out only (it has no open port): every few seconds it asks `GET /commands/next`.
When there is a command it runs it through the Executor (which checks its own allowlist) and sends the
result with `POST /commands/{id}/result`. It runs in its own thread, so a slow restart never stops the
metrics, which are exactly what show whether the restart worked.
"""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import httpx

from collector.actions import ActionResult, Command, Executor

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_SEC = 10.0
REPORT_ATTEMPTS = 4
REPORT_BACKOFF_SEC = 2.0
AUTH_FAILURE_PAUSE_SEC = 60.0
REMEMBERED_IDS = 200
MONITOR_ONLY = "This collector is in monitor-only mode (ALLOW_ACTIONS is off), so nothing was run."


class CommandApi:
    def __init__(self, api_url: str, token: str, client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep):
        self._url = api_url
        self._sleep = sleep
        self._client = client or httpx.Client(
            timeout=REQUEST_TIMEOUT_SEC,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "WatchDog-Collector/0.1"},
        )
        self.auth_failed = False

    def close(self) -> None:
        self._client.close()

    def next(self) -> Command | None:
        """The approved command for this site, or None (nothing to do, or the API could not be reached)."""
        try:
            response = self._client.get(f"{self._url}/commands/next")
        except httpx.HTTPError as exc:
            log.debug("could not ask for commands: %s", type(exc).__name__)
            return None
        if response.status_code in (401, 403):
            self.auth_failed = True
            log.error("API rejected the collector token (HTTP %d). Check COLLECTOR_TOKEN.", response.status_code)
            return None
        self.auth_failed = False
        if not response.is_success:
            return None
        try:
            item = response.json().get("command")
        except (ValueError, AttributeError):
            log.warning("the API answered with something that is not JSON")
            return None
        if item is None:
            return None
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("action"), str) or not isinstance(item.get("target"), str):
            log.warning("the API sent a command that could not be read, ignoring it")
            return None
        params = item.get("params")
        return Command(id=item["id"], action=item["action"], target=item["target"], params=params if isinstance(params, dict) else {"unexpected": params})

    def report(self, command_id: str, result: ActionResult) -> bool:
        """Send the result. A network problem or a busy API is retried a few times; an answer that says no is not."""
        body: dict[str, Any] = {"status": "done" if result.ok else "failed"}
        if result.output:
            body["output"] = result.output
        if result.error:
            body["error"] = result.error
        for attempt in range(1, REPORT_ATTEMPTS + 1):
            try:
                response = self._client.post(f"{self._url}/commands/{command_id}/result", json=body)
            except httpx.HTTPError as exc:
                log.warning("could not send the result (try %d): %s", attempt, type(exc).__name__)
            else:
                if response.is_success:
                    return True
                if response.status_code not in (429, 500, 502, 503, 504):
                    # The API said no (for example the command already timed out). Sending it again cannot change that.
                    log.warning("the API did not take the result (HTTP %d)", response.status_code)
                    return False
            if attempt < REPORT_ATTEMPTS:
                self._sleep(REPORT_BACKOFF_SEC * attempt)
        log.error("gave up sending the result of command %s; the API will mark it failed on its own", command_id)
        return False


def handle_one(api: CommandApi, executor: Executor, allow_actions: bool, seen: deque[str]) -> bool:
    """Ask for one command and deal with it. Returns True if there was one."""
    command = api.next()
    if command is None:
        return False
    if command.id in seen:
        # The API gave the same command twice: it is never run twice.
        log.warning("command %s was already handled, ignoring it", command.id)
        return True
    seen.append(command.id)

    if not allow_actions:
        result = ActionResult(False, error=MONITOR_ONLY)
    else:
        log.info("running %s on %s", command.action, command.target)
        try:
            result = executor.run(command)
        except Exception:
            # The executor is written not to raise, but a command must never be left running because of a bug.
            log.exception("the executor crashed on command %s", command.id)
            result = ActionResult(False, error="The collector hit an unexpected error. Nothing more was done.")
        log.info("%s %s: %s", command.action, command.target, "done" if result.ok else f"failed ({result.error})")
    api.report(command.id, result)
    return True


def run_poller(api: CommandApi, executor: Executor, *, allow_actions: bool, interval_sec: float, stop: threading.Event) -> None:
    """Poll until `stop` is set. A bug in one round is logged and the next round still happens."""
    seen: deque[str] = deque(maxlen=REMEMBERED_IDS)
    log.info("listening for approved actions every %ss (%s)", interval_sec, "actions allowed" if allow_actions else "monitor-only")
    while not stop.is_set():
        busy = False
        try:
            busy = handle_one(api, executor, allow_actions, seen)
        except Exception:
            log.exception("command round failed, continuing")
        if api.auth_failed:
            stop.wait(AUTH_FAILURE_PAUSE_SEC)  # a wrong token will not fix itself in five seconds
        elif not busy:
            stop.wait(interval_sec)
