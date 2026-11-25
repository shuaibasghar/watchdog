"""The collector's side of the approval path, run on the simulated server.

When the owner approves a restart, the collector picks it up and does the real work: restart, then check that the
container is back and that the site answers, and only then report. This module runs the REAL `Executor` of
collector/collector/actions.py against a simulated Docker and a simulated site, with a clock that does not wait.

`unverified=True` runs the ABLATION "no verification step": the same restart, but the collector reports success as soon
as the restart was accepted, without looking at the container or the site. That subclass lives here, in the evaluation,
so the real collector has no switch that could turn its verification off.

Everything is SIMULATED.
"""

from dataclasses import dataclass

from collector.actions import ActionResult, Command, ContainerInfo, Executor
from collector.site_check import SiteCheck

from eval.faults.world_facts import ALLOWED_CONTAINERS, RESTART_FIXES, SERVICES, STOPPED_WHILE_ACTIVE
from eval.world import World

VERIFY_SEC = 60
SITE_URL = "http://shop.example"
ANSWERING = SiteCheck(is_up=True, http_status=200, response_time_ms=180)
NOT_ANSWERING = SiteCheck(is_up=False, http_status=500, response_time_ms=40)


class SimClock:
    """Time that only moves when something sleeps, so a 60 second wait takes no time."""

    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class SimContainers:
    """Docker as the simulated server shows it. Only the allowed container carries the label that lets an action touch it."""

    STARTING_POLLS = 2  # inspects that still see the container restarting

    def __init__(self, world: World):
        self.world, self.restarted, self._polls = world, [], 0

    def _stopped_now(self, name: str) -> bool:
        point_active = self.world.fault is not None and self.world.fault.active(self.world.t)
        return point_active and STOPPED_WHILE_ACTIVE.get(self.world.scenario) == name

    def inspect(self, name: str) -> ContainerInfo | None:
        if name not in SERVICES:
            return None
        labels = {"watchdog.allow": "true"} if name in ALLOWED_CONTAINERS else {}
        if name in self.restarted:
            self._polls += 1
            if self._polls <= self.STARTING_POLLS:
                return ContainerInfo(labels=labels, running=False, restarting=True, health=None, name=name)
            return ContainerInfo(labels=labels, running=True, restarting=False, health=None, name=name)
        return ContainerInfo(labels=labels, running=not self._stopped_now(name), restarting=False, health=None, name=name)

    def restart(self, name: str) -> None:
        self.restarted.append(name)

    def list_monitored(self) -> list[str]:
        return list(SERVICES)

    def logs(self, name, since, tail) -> str:
        return ""


class SimPm2:
    def statuses(self) -> dict[str, str]:
        return {}

    def restart(self, name: str) -> None:
        raise AssertionError("this site does not run under PM2")


class SimSite:
    """What the site answers. A restart fixes it only for the faults a restart can fix (world_facts.RESTART_FIXES)."""

    def __init__(self, world: World, containers: SimContainers):
        self.world, self.containers = world, containers

    def answering(self) -> bool:
        if self.containers.restarted and self.world.scenario in RESTART_FIXES:
            return True
        point = self.world._points.get(self.world.t)
        return bool(point is not None and point.is_up)

    def __call__(self, url: str) -> SiteCheck:
        return ANSWERING if self.answering() else NOT_ANSWERING


class UnverifiedExecutor(Executor):
    """ABLATION: the collector without its verification step. It restarts and reports success at once."""

    def _verify(self, deadline, ready, what, seconds=None):  # noqa: ANN001
        return 0.0

    def _finish(self, done, deadline, verb="Restarted", seconds=None):  # noqa: ANN001
        return ActionResult(True, output=f"{done}; not checked afterwards")


@dataclass
class SimOutcome:
    ok: bool
    output: str
    error: str | None
    site_answering: bool  # the truth after the restart, as the simulated site would answer


def run_restart(world: World, command: Command, *, unverified: bool = False) -> SimOutcome:
    """Run an approved command the way the collector would, and say what really happened to the site."""
    clock, containers = SimClock(), SimContainers(world)
    site = SimSite(world, containers)
    cls = UnverifiedExecutor if unverified else Executor
    executor = cls(
        containers=containers, pm2=SimPm2(), pm2_allowlist=frozenset(), site_url=SITE_URL, verify_sec=VERIFY_SEC,
        site_check=site, clock=clock.clock, sleep=clock.sleep,
    )
    result = executor.run(command)
    return SimOutcome(result.ok, result.output, result.error, site.answering())
