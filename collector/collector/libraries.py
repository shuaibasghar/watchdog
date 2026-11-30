"""The libraries the website itself uses (not the server's operating system packages): read from the lock files that sit next to the
website's code, as a list of "name and exact version". WatchDog's API then asks a public vulnerability database whether any of those
versions has a known security problem.

It only READS: it opens lock files (package-lock.json, requirements.txt, Pipfile.lock, poetry.lock, composer.lock), runs no package
manager, executes nothing from the project and never opens a file bigger than a few megabytes. No path and no source code leaves the
machine: what is sent is the project's folder NAME, the library names and their versions.

Where to look, without being told: the folders that Docker Compose started the containers from (every compose container carries the
label `com.docker.compose.project.working_dir`), plus the folders listed in APP_PATHS. Only folders this user can read are used.
"""

import json
import logging
import os
import re
from collections.abc import Callable, Iterable
from typing import Any

log = logging.getLogger(__name__)

COMPOSE_DIR_LABEL = "com.docker.compose.project.working_dir"
REPORT_EVERY_SEC = 12 * 3600
MAX_DEPTH = 3
MAX_FILES = 30
MAX_FILE_BYTES = 5_000_000
MAX_PACKAGES = 2500
SKIP_DIRS = {"node_modules", ".git", ".svn", "venv", ".venv", "env", "__pycache__", "vendor", "site-packages", "dist", "build", ".next", ".cache", "target"}
NAME_OK = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9@/_.~+-]{0,213}$")
VERSION_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~!-]{0,63}$")

Package = tuple[str, str, str]  # (ecosystem as the vulnerability database names it, name, exact version)


def _load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def parse_package_lock(path: str) -> list[Package]:
    """npm: the production libraries only (a library that is only for development is not on the server)."""
    data = _load_json(path)
    found: list[Package] = []
    if isinstance(data.get("packages"), dict):  # lockfileVersion 2 and 3
        for key, value in data["packages"].items():
            if not key or not isinstance(value, dict) or value.get("dev") or value.get("link"):
                continue
            name = key.rsplit("node_modules/", 1)[-1]
            if isinstance(value.get("version"), str):
                found.append(("npm", name, value["version"]))
    elif isinstance(data.get("dependencies"), dict):  # lockfileVersion 1

        def walk(tree: dict[str, Any]) -> None:
            for name, value in tree.items():
                if not isinstance(value, dict) or value.get("dev"):
                    continue
                if isinstance(value.get("version"), str):
                    found.append(("npm", name, value["version"]))
                if isinstance(value.get("dependencies"), dict):
                    walk(value["dependencies"])

        walk(data["dependencies"])
    return found


_REQ = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9][A-Za-z0-9._+!-]*)")


def parse_requirements(path: str) -> list[Package]:
    """pip: only exactly pinned lines (name==version) tell which version is installed."""
    found: list[Package] = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if m := _REQ.match(line.split("#", 1)[0]):
                found.append(("PyPI", m.group(1), m.group(2)))
    return found


def parse_pipfile_lock(path: str) -> list[Package]:
    data = _load_json(path)
    return [
        ("PyPI", name, v["version"].lstrip("="))
        for name, v in (data.get("default") or {}).items()
        if isinstance(v, dict) and isinstance(v.get("version"), str)
    ]


_POETRY = re.compile(r'\[\[package\]\]\s*\nname = "([^"]+)"\s*\nversion = "([^"]+)"([^\[]*)')


def parse_poetry_lock(path: str) -> list[Package]:
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    # A package marked as only for development ("optional" groups or category = "dev") is not on the server.
    return [("PyPI", m.group(1), m.group(2)) for m in _POETRY.finditer(text) if 'category = "dev"' not in m.group(3)]


def parse_composer_lock(path: str) -> list[Package]:
    data = _load_json(path)
    return [
        ("Packagist", p["name"], p["version"].lstrip("v"))
        for p in data.get("packages") or []
        if isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("version"), str)
    ]


PARSERS: dict[str, Callable[[str], list[Package]]] = {
    "package-lock.json": parse_package_lock,
    "requirements.txt": parse_requirements,
    "Pipfile.lock": parse_pipfile_lock,
    "poetry.lock": parse_poetry_lock,
    "composer.lock": parse_composer_lock,
}


def find_lockfiles(root: str, walk: Callable[[str], Iterable] = lambda r: os.walk(r, followlinks=False)) -> list[str]:
    """The lock files under `root`, at most MAX_DEPTH folders down, never inside node_modules, .git, a virtualenv and the like."""
    found: list[str] = []
    base_depth = root.rstrip(os.sep).count(os.sep)
    for folder, dirs, files in walk(root):
        depth = folder.rstrip(os.sep).count(os.sep) - base_depth
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")) if depth < MAX_DEPTH else []
        found.extend(os.path.join(folder, name) for name in sorted(files) if name in PARSERS)
    return found


def compose_folders(containers: Any, names: list[str]) -> list[str]:
    """The folders Docker Compose started the containers from, from their labels."""
    seen: dict[str, None] = {}
    for name in names[:100]:
        try:
            info = containers.inspect(name)
            folder = (getattr(info, "labels", None) or {}).get(COMPOSE_DIR_LABEL)
        except Exception:  # noqa: BLE001 - a container that cannot be looked at is just not used
            continue
        if isinstance(folder, str) and folder.startswith("/"):
            seen[folder] = None
    return list(seen)


def read_libraries(
    roots: list[str], find: Callable[[str], list[str]] = find_lockfiles, exists: Callable[[str], bool] = os.path.isdir,
    size: Callable[[str], int] = os.path.getsize,
) -> dict[str, Any] | None:
    """{"projects": [{"name", "ecosystem", "packages"}], "packages": [[ecosystem, name, version], ...], "truncated": bool}, or None when
    no lock file was found or none could be read."""
    projects: list[dict[str, Any]] = []
    packages: dict[Package, None] = {}
    files = 0
    for root in dict.fromkeys(roots):
        if not exists(root):
            continue
        for path in find(root):
            if files >= MAX_FILES:
                break
            files += 1
            try:
                if size(path) > MAX_FILE_BYTES:
                    continue
                parsed = PARSERS[os.path.basename(path)](path)
            except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
                log.info("could not read a lock file (%s)", type(exc).__name__)
                continue
            good = [p for p in parsed if NAME_OK.fullmatch(p[1]) and VERSION_OK.fullmatch(p[2])]
            if not good:
                continue
            for item in good:
                packages.setdefault(item, None)
            folder = os.path.basename(os.path.dirname(path)) or "app"
            projects.append({"name": folder[:60], "ecosystem": good[0][0], "packages": len(set(good))})
    if not projects:
        return None
    flat = [list(p) for p in packages]
    return {"projects": projects[:MAX_FILES], "packages": flat[:MAX_PACKAGES], "truncated": len(flat) > MAX_PACKAGES}


class LibrariesReporter:
    """Hands out the list on the first cycle and then every twelve hours: libraries do not change every 30 seconds."""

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
        except Exception:  # noqa: BLE001 - looking at lock files must never cost a sample
            log.exception("could not look at the libraries")
            return None
