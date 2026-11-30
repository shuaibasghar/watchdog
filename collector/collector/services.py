"""Reports which containers and PM2 processes are running, so the dashboard and the agent can see it.

Which ones: Docker containers that carry the label `watchdog.monitor=true` (or `watchdog.allow=true`, which also
lets an action touch them), and the PM2 processes named in `PM2_MONITOR` or `PM2_ALLOWLIST`. Nothing else on the
server is looked at or sent. Only names, a state, a health word, an uptime and a restart count leave the machine.

A snapshot is all or nothing: if Docker (or PM2) cannot be read, nothing is sent this time, so the API keeps what
it knew instead of treating "could not look" as "everything is gone".
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from collector.actions import (
    NAME_PATTERN,
    ActionFailed,
    ContainerInfo,
    ContainerRuntime,
    Pm2,
)

log = logging.getLogger(__name__)

MAX_SERVICES = 50


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    kind: str  # container or pm2
    state: str  # running, restarting or stopped
    health: str | None  # healthy, unhealthy or starting, when there is a health check
    uptime_seconds: int | None
    restarts: int
    image: str | None = None  # the image a container runs, such as nginx:1.27 (no tag secrets: see clean_image)


IMAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,119}$")


def clean_image(image: str) -> str | None:
    """The image name if it looks like one; anything else (or anything with login details in it) is not sent."""
    image = (image or "").strip()
    if not IMAGE_PATTERN.fullmatch(image) or re.search(r"[^/@\s]+:[^/@\s]+@(?!sha256:)", image):
        return None
    return image


def container_state(info: ContainerInfo) -> str:
    if info.restarting:
        return "restarting"
    return "running" if info.running else "stopped"


def pm2_state(status: str) -> str:
    # launching and waiting restart mean it is on its way back, which is not the same as stopped.
    if status == "online":
        return "running"
    return "restarting" if status in ("launching", "waiting restart") else "stopped"


def uptime_since(started_at: str | None, now: datetime) -> int | None:
    """Seconds since Docker's StartedAt. Docker writes nanoseconds and a never-started container as year 1."""
    if not started_at or started_at.startswith("0001-"):
        return None
    cleaned = re.sub(r"(\.\d{1,6})\d*", r"\1", started_at).replace("Z", "+00:00")
    try:
        started = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return max(0, int((now - started).total_seconds()))


class ServiceReader:
    def __init__(self, containers: ContainerRuntime, pm2: Pm2, pm2_monitored: Iterable[str] = (), *, docker: bool = True):
        self._containers, self._pm2 = containers, pm2
        self._pm2_monitored = sorted(set(pm2_monitored))
        self._docker = docker
        self._failing = False

    @property
    def enabled(self) -> bool:
        return self._docker or bool(self._pm2_monitored)

    def read(self, now: datetime) -> list[ServiceStatus] | None:
        """The snapshot, or None when it could not be taken (or there is nothing to report on)."""
        if not self.enabled:
            return None
        try:
            services = self._containers_part(now) if self._docker else []
            services += self._pm2_part(now)
        except Exception as exc:  # one bad read must never stop the collector
            if not self._failing:
                log.warning("could not read the containers or processes, not reporting them for now: %s", type(exc).__name__ if not isinstance(exc, ActionFailed) else exc)
            self._failing = True
            return None
        if self._failing:
            log.info("reading containers and processes works again")
            self._failing = False
        return services[:MAX_SERVICES]

    def _containers_part(self, now: datetime) -> list[ServiceStatus]:
        found = []
        for name in self._containers.list_monitored()[:MAX_SERVICES]:
            if not NAME_PATTERN.fullmatch(name):
                continue  # a name the dashboard could not store; it is skipped, not guessed at
            info = self._containers.inspect(name)
            if info is None:
                continue  # it disappeared between the list and the look
            state = container_state(info)
            found.append(
                ServiceStatus(
                    name=name, kind="container", state=state,
                    health=info.health if info.health in ("healthy", "unhealthy", "starting") else None,
                    uptime_seconds=uptime_since(info.started_at, now) if state == "running" else None,
                    restarts=max(0, info.restart_count),
                    image=clean_image(info.image),
                )
            )
        return found

    def _pm2_part(self, now: datetime) -> list[ServiceStatus]:
        if not self._pm2_monitored:
            return []
        known = self._pm2.processes()
        found = []
        for name in self._pm2_monitored:
            process = known.get(name)
            if process is None:
                # Named but not in PM2's list: it was deleted or never started. That is not running.
                found.append(ServiceStatus(name, "pm2", "stopped", None, None, 0))
                continue
            state = pm2_state(process.status)
            uptime = int(now.timestamp() - process.started_ms / 1000) if state == "running" and process.started_ms else None
            found.append(ServiceStatus(name, "pm2", state, None, max(0, uptime) if uptime is not None else None, max(0, process.restarts)))
        return found
