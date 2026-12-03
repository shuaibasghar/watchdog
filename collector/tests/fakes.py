"""Stand-ins for Docker, PM2, the clock and the site, so the executor can be tested without any of them."""

from collector.actions import ContainerInfo
from collector.site_check import SiteCheck

UP = SiteCheck(is_up=True, http_status=200, response_time_ms=180)
DOWN = SiteCheck(is_up=False, http_status=None, response_time_ms=None)


def container(*, allowed=True, running=True, restarting=False, health=None, labels=None) -> ContainerInfo:
    base = {"watchdog.allow": "true"} if allowed else {}
    return ContainerInfo(labels={**base, **(labels or {})}, running=running, restarting=restarting, health=health)


class FakeContainers:
    """`after_restart` is what inspect answers, one item per call, once restart has been called (the last one repeats)."""

    def __init__(self, info: ContainerInfo | None, after_restart: list[ContainerInfo | None] | None = None, restart_error: Exception | None = None):
        self.info, self.after = info, after_restart or [container()]
        self.restart_error = restart_error
        self.restarted: list[str] = []
        self.stopped: list[str] = []
        self.started: list[str] = []
        self.inspected: list[str] = []
        self._calls_after = 0

    def inspect(self, name: str):
        self.inspected.append(name)
        if not (self.restarted or self.stopped or self.started):
            return self.info
        item = self.after[min(self._calls_after, len(self.after) - 1)]
        self._calls_after += 1
        return item

    def restart(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.restarted.append(name)

    def stop(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.stopped.append(name)

    def start(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.started.append(name)


class FakePm2:
    def __init__(self, before: dict[str, str], after: list[dict[str, str]] | None = None, restart_error: Exception | None = None):
        self.before, self.after = before, after or [{**before, **{k: "online" for k in before}}]
        self.restart_error = restart_error
        self.restarted: list[str] = []
        self.stopped: list[str] = []
        self.started: list[str] = []
        self._calls_after = 0

    def statuses(self) -> dict[str, str]:
        if not (self.restarted or self.stopped or self.started):
            return self.before
        item = self.after[min(self._calls_after, len(self.after) - 1)]
        self._calls_after += 1
        return item

    def restart(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.restarted.append(name)

    def stop(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.stopped.append(name)

    def start(self, name: str) -> None:
        if self.restart_error:
            raise self.restart_error
        self.started.append(name)


class FakeTime:
    """A clock that only moves when something sleeps, so a 60 second wait takes no time."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class FakeSite:
    """`answers` are the checks in order (the last repeats)."""

    def __init__(self, answers: list[SiteCheck]):
        self.answers, self.calls = answers, 0

    def __call__(self, url: str) -> SiteCheck:
        item = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        return item
