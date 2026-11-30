"""What the collector can see about the server it runs on: Docker or PM2, Caddy or Nginx.

The owner picks the runtime and the proxy when the site is added, and people get it wrong or change it later. This looks at
the machine and says what it finds, so the dashboard can show "found Docker and Caddy" next to "you said PM2", and so the
collector can say what it could read but was not told to (an access log in the usual place with no path set).

It only LOOKS: it lists containers the way the services report already does, asks PM2 for its list, and checks whether a
file exists at the usual place. It reads no file content and sends no path. What is sent is a handful of words and numbers
(see `apps/api/app/environment_store.py` for what the API accepts).
"""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from collector.actions import ActionFailed, ContainerRuntime, Pm2

log = logging.getLogger(__name__)

# Where the web servers write their access log when nobody changed it.
USUAL_LOGS = {"caddy": "/var/log/caddy/access.log", "nginx": "/var/log/nginx/access.log"}
SETTING_NAMES = {"caddy": "CADDY_LOG_PATH", "nginx": "NGINX_ACCESS_LOG"}
# A web server that is installed on the server itself leaves its configuration at the usual place, even when it writes no log.
CONFIG_FILES = {"caddy": "/etc/caddy/Caddyfile", "nginx": "/etc/nginx/nginx.conf"}
REPORT_EVERY_SEC = 6 * 3600
MAX_HINTS = 5


@dataclass(frozen=True)
class Probe:
    """What was configured, so detection never needs the whole settings object."""

    caddy_log_path: str = ""
    caddy_journal: bool = False
    nginx_access_log: str = ""
    services_docker: bool = True
    pm2_monitor_set: bool = False


def detect(containers: ContainerRuntime | None, pm2: Pm2 | None, probe: Probe, exists: Callable[[str], bool] = os.path.isfile) -> dict[str, Any]:
    """Returns {"docker", "pm2", "monitored_containers", "pm2_processes", "proxy", "hints"}. Never raises."""
    hints: list[str] = []

    docker, monitored = False, 0
    names: list[str] = []
    if containers is not None and probe.services_docker:
        try:
            names = list(containers.list_monitored())
            monitored = len(names)
            docker = True
        except (ActionFailed, OSError, AttributeError) as exc:
            log.info("Docker could not be reached for detection: %s", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001 - an HTTP error or anything else from the runtime
            log.info("Docker could not be reached for detection: %s", type(exc).__name__)
    if docker and monitored == 0:
        hints.append("Docker is reachable, but no container has the label watchdog.monitor=true, so none is reported.")

    pm2_found, processes = False, 0
    if pm2 is not None:
        try:
            processes = len(pm2.processes())
            pm2_found = True
        except (ActionFailed, OSError):
            pass
        except Exception as exc:  # noqa: BLE001
            log.info("PM2 could not be asked for detection: %s", type(exc).__name__)
    if pm2_found and processes > 0 and not probe.pm2_monitor_set:
        hints.append("PM2 is running processes, but PM2_MONITOR and PM2_ALLOWLIST are empty, so none is reported.")

    configured = {"caddy": probe.caddy_log_path, "nginx": probe.nginx_access_log}
    proxy = "caddy" if probe.caddy_journal and not probe.caddy_log_path else "none"
    for name, path in configured.items():
        if path and exists(path):
            proxy = name
            break
    else:
        # Nothing set up: is a web server writing a log at the usual place?
        found = [name for name, path in USUAL_LOGS.items() if not configured[name] and exists(path)]
        if found:
            proxy = found[0] if len(found) == 1 else "unknown"
            for name in found:
                hints.append(f"A {name.title()} access log exists at the usual place, but {SETTING_NAMES[name]} is not set, so no request counts are read.")
    for name, path in configured.items():
        if path and not exists(path):
            hints.append(f"{SETTING_NAMES[name]} is set, but there is no file there (yet).")

    # No log FILE: the web server may still be there, in a container (its log is the container's output, which the collector reads)
    # or installed on the server without an access log. Saying so is better than "no web server found".
    if proxy == "none":
        kinds = web_servers(containers if docker else None, names, exists)
        if kinds:
            proxy = next(iter(kinds)) if len(kinds) == 1 else "unknown"
            for kind, where in kinds.items():
                label = kind.title()
                if where:
                    hints.append(f"{label} runs in the container {where}. Its log is read from the container; if no requests show up, turn on its access log (in a Caddyfile, add `log` to the site block).")
                elif kind == "caddy":
                    hints.append("Caddy is installed here but writes no access log. Add `log { output file /var/log/caddy/access.log }` to the site block and the collector finds it by itself.")
                else:
                    hints.append("Nginx is installed here but no access log was found at the usual places. Set NGINX_ACCESS_LOG in the collector settings.")

    return {"docker": docker, "pm2": pm2_found, "monitored_containers": monitored, "pm2_processes": processes, "proxy": proxy, "hints": hints[:MAX_HINTS]}


def web_servers(containers: ContainerRuntime | None, names: list[str], exists: Callable[[str], bool]) -> dict[str, str]:
    """{"caddy": "container name" or "", "nginx": ...} for the web servers found: running in a container (by its image or its name), else
    installed on the server (by its configuration file). The value is the container's name, or an empty string for an installed one."""
    found: dict[str, str] = {}
    for name in names[:50]:
        image = ""
        try:
            info = containers.inspect(name) if containers is not None and hasattr(containers, "inspect") else None
            image = (getattr(info, "image", "") or "").lower()
        except Exception:  # noqa: BLE001 - without the image the name is still looked at
            pass
        for kind in ("caddy", "nginx"):
            if kind not in found and (kind in image or kind in name.lower()):
                found[kind] = name
    for kind, path in CONFIG_FILES.items():
        if kind not in found and exists(path):
            found[kind] = ""
    return found


class EnvironmentReporter:
    """Hands out the detection result on the first cycle and then every few hours, so it is not looked at (or sent) every 30 seconds."""

    def __init__(self, run: Callable[[], dict[str, Any]], clock: Callable[[], float]):
        self._run, self._clock = run, clock
        self._next = 0.0

    def read(self) -> dict[str, Any] | None:
        now = self._clock()
        if now < self._next:
            return None
        self._next = now + REPORT_EVERY_SEC
        try:
            return self._run()
        except Exception:  # noqa: BLE001 - looking around must never cost a sample
            log.exception("could not look at the environment")
            return None
