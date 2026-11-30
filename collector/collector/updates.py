"""What is out of date on the server: how many packages can be updated, how many of those are security updates, and whether the
server is waiting for a restart (the "System restart required" message at login).

It only LOOKS, as a normal user: `apt list --upgradable` reads the package lists that are already on the machine, and the restart
flag is a file. It installs and changes nothing. What is sent is a few numbers, a flag and the first package names (see
`apps/api/app/updates_store.py` for what the API accepts). On a server without apt nothing is sent.

It runs on the first cycle and then every few hours: updates do not change every 30 seconds.
"""

import logging
import os
import re
import subprocess
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

REPORT_EVERY_SEC = 6 * 3600
APT_TIMEOUT_SEC = 60
MAX_NAMES = 10
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,62}$")
REBOOT_FLAG = "/var/run/reboot-required"
OS_RELEASE = "/etc/os-release"


def run_apt() -> str | None:
    """The text of `apt list --upgradable`, or None when apt is not there or fails."""
    try:
        done = subprocess.run(
            ["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=APT_TIMEOUT_SEC,
            env={"LANG": "C", "LC_ALL": "C", "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def parse_upgradable(text: str) -> tuple[list[str], list[str]]:
    """(security package names, other package names) from the output of `apt list --upgradable`."""
    security: list[str] = []
    other: list[str] = []
    for line in text.splitlines():
        # name/jammy-updates,jammy-security 1.2.3 amd64 [upgradable from: 1.2.2]
        match = re.match(r"^([^/\s]+)/(\S+)\s", line)
        if not match:
            continue
        name, suites = match.groups()
        (security if "security" in suites.lower() else other).append(name)
    return security, other


def os_name(read: Callable[[str], str] | None = None) -> str | None:
    try:
        text = (read or (lambda p: open(p, encoding="utf-8").read()))(OS_RELEASE)
    except OSError:
        return None
    found = re.search(r'^PRETTY_NAME="?([^"\n]{1,60})"?$', text, re.MULTILINE)
    return found.group(1) if found else None


def read_updates(run: Callable[[], str | None] = run_apt, exists: Callable[[str], bool] = os.path.exists) -> dict[str, Any] | None:
    """{"upgradable", "security", "reboot_required", "packages", "os"}, or None when the packages cannot be looked at."""
    text = run()
    if text is None:
        return None
    security, other = parse_upgradable(text)
    packages = [n for n in [*security, *other] if NAME_PATTERN.fullmatch(n)][:MAX_NAMES]
    return {
        "upgradable": len(security) + len(other),
        "security": len(security),
        "reboot_required": bool(exists(REBOOT_FLAG)),
        "packages": packages,
        "os": os_name(),
    }


class UpdatesReporter:
    """Hands out the result on the first cycle and then every few hours, so apt is not asked every 30 seconds."""

    def __init__(self, run: Callable[[], dict[str, Any] | None], clock: Callable[[], float]):
        self._run, self._clock = run, clock
        self._next = 0.0

    def read(self) -> dict[str, Any] | None:
        now = self._clock()
        if now < self._next:
            return None
        self._next = now + REPORT_EVERY_SEC
        try:
            return self._run()
        except Exception:  # noqa: BLE001 - looking at the packages must never cost a sample
            log.exception("could not look at the package updates")
            return None
