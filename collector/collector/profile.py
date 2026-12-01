"""What a DevOps engineer reads once, learned once: how the website is deployed on THIS server, and the runbooks to redeploy it, roll it back
and restart its parts. Saved on the server; the dashboard shows exactly what each runbook runs.

How it learns (read only, as root, when the install command is run with WD_RUNBOOKS=1):
- the Docker Compose projects of the running containers (their labels: project, folder, compose files, service);
- whether the project's folder is a git repository, its branch, its current commit and whether it has uncommitted changes;
- who owns the folder (the runbooks run as that user, never as root and never as the collector's own user).

What it writes (only root can, and only into folders owned by root):
- small shell scripts, generated from fixed templates in this file (`git pull --ff-only`, `docker compose up -d --build`, `git checkout`
  of the version that was running before). Nothing a model or the API says ever becomes part of a script;
- a deploy file (`deploy.json`) that the collector already knows how to use: an entry per container and an entry `app-<project>` for the
  whole app, with the containers that must be running again afterwards;
- a sudoers file that lets the collector's user run exactly those scripts, one by one, as the folder's owner (checked with visudo).

What it does NOT do: it does not run a command a person or a model typed. The API only ever sends a runbook NAME ("redeploy app-shop");
what runs is what is written here. Run the install command again to learn again after the deployment changes.
"""

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from collector.actions import NAME_PATTERN

log = logging.getLogger(__name__)

STATE_DIR = "/var/lib/watchdog-collector"
RUNBOOK_DIR = f"{STATE_DIR}/runbooks"
PROFILE_PATH = f"{STATE_DIR}/profile.json"
DEPLOY_PATH = "/etc/watchdog-collector/deploy.json"
SUDOERS_PATH = "/etc/sudoers.d/watchdog-runbooks"
SERVICE_USER = "watchdog"

LABEL_PROJECT = "com.docker.compose.project"
LABEL_FOLDER = "com.docker.compose.project.working_dir"
LABEL_FILES = "com.docker.compose.project.config_files"
LABEL_SERVICE = "com.docker.compose.service"
USER_OK = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
LAST_GOOD = ".git/watchdog-last-good"  # inside the repository, so the folder's owner can write it
MAX_PROJECTS = 20
TIMEOUT_SEC = 900

Run = Callable[[list[str]], tuple[int, str]]


@dataclass
class Git:
    branch: str = ""
    commit: str = ""
    dirty: bool = False


@dataclass
class Project:
    name: str
    folder: str
    files: list[str]
    services: dict[str, str]  # compose service -> container name
    owner: str
    git: Git | None = None


@dataclass
class Runbook:
    target: str
    kind: str  # "app" or "service"
    scripts: dict[str, str] = field(default_factory=dict)  # "redeploy" / "rollback" -> script text
    commands: dict[str, list[str]] = field(default_factory=dict)  # the same, as the lines a person can read
    verify: list[str] = field(default_factory=list)
    project: str = ""
    owner: str = "root"


def run_program(args: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=30, stdin=subprocess.DEVNULL, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return done.returncode, done.stdout.strip()


# ---- learning

def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "-", value).strip("-.")[:50]
    return cleaned if NAME_PATTERN.fullmatch(cleaned or "x") and cleaned else "app"


def owner_of(folder: str, stat: Callable[[str], Any] = os.stat, name_of: Callable[[int], str] | None = None) -> str:
    if name_of is None:
        def name_of(uid: int) -> str:  # noqa: F811 - the user database exists on Linux only, so it is imported when needed
            import pwd

            return pwd.getpwuid(uid).pw_name
    try:
        return name_of(stat(folder).st_uid)
    except (OSError, KeyError):
        return "root"


def read_git(folder: str, run: Run = run_program) -> Git | None:
    """Branch, commit and whether there are uncommitted changes, or None when the folder is not a git repository."""
    base = ["git", "-c", f"safe.directory={folder}", "-C", folder]
    code, inside = run([*base, "rev-parse", "--is-inside-work-tree"])
    if code != 0 or inside.strip() != "true":
        return None
    _, branch = run([*base, "rev-parse", "--abbrev-ref", "HEAD"])
    _, commit = run([*base, "rev-parse", "HEAD"])
    _, changes = run([*base, "status", "--porcelain", "--untracked-files=no"])
    branch = branch.strip()
    return Git(branch="" if branch == "HEAD" else branch[:100], commit=commit.strip()[:40], dirty=bool(changes.strip()))


def discover_projects(containers: Any, names: list[str], run: Run = run_program, exists: Callable[[str], bool] = os.path.isdir, owner: Callable[[str], str] = owner_of) -> list[Project]:
    """The Compose projects behind the running containers, read from their labels."""
    found: dict[str, Project] = {}
    for container in names[:200]:
        try:
            labels = getattr(containers.inspect(container), "labels", None) or {}
        except Exception:  # noqa: BLE001 - one container that cannot be looked at is skipped
            continue
        project, folder, service = labels.get(LABEL_PROJECT), labels.get(LABEL_FOLDER), labels.get(LABEL_SERVICE)
        if not (isinstance(project, str) and isinstance(folder, str) and folder.startswith("/") and isinstance(service, str) and exists(folder)):
            continue
        if not (NAME_PATTERN.fullmatch(service) and NAME_PATTERN.fullmatch(container)):
            continue  # a name that is not plain is never put into a script or the deploy file
        files = [f for f in str(labels.get(LABEL_FILES) or "").split(",") if f.startswith("/")]
        entry = found.setdefault(project, Project(name=safe_name(project), folder=folder, files=files, services={}, owner=owner(folder)))
        entry.services[service] = container
    projects = list(found.values())[:MAX_PROJECTS]
    for p in projects:
        p.git = read_git(p.folder, run)
    return projects


# ---- the runbooks (fixed templates)

def compose_words(compose_prog: tuple[str, ...], files: list[str]) -> list[str]:
    words = list(compose_prog)
    for f in files:
        words += ["-f", f]
    return words


def _script(lines: list[str], why: str) -> str:
    return "#!/bin/sh\n# Written by WatchDog from what it found on this server. " + why + "\n# Do not edit: run the install command again to learn again.\nset -eu\n" + "\n".join(lines) + "\n"


def plan_runbooks(project: Project, compose_prog: tuple[str, ...] = ("/usr/bin/docker", "compose")) -> list[Runbook]:
    """The runbooks of one project: the whole app (redeploy, rollback) and each service (redeploy)."""
    compose = " ".join(shlex.quote(w) for w in compose_words(compose_prog, project.files))
    name = " ".join(os.path.basename(w) for w in compose_prog)  # "docker compose" or "docker-compose", for reading
    folder = shlex.quote(project.folder)
    git = project.git
    app = Runbook(target=f"app-{project.name}"[:63], kind="app", verify=sorted(project.services.values()), project=project.name, owner=project.owner)

    redeploy, shown = [f"cd {folder}"], []
    if git is not None:
        if git.branch:
            redeploy += [f"git checkout -q {shlex.quote(git.branch)}"]
            shown.append(f"git checkout {git.branch}")
        redeploy += [
            'if [ -n "$(git status --porcelain --untracked-files=no)" ]; then echo "the folder has uncommitted changes, so nothing was pulled over them" >&2; exit 2; fi',
            f"git rev-parse HEAD > {LAST_GOOD}",
            "git pull --ff-only",
        ]
        shown += ["stop if the folder has uncommitted changes", f"remember the running commit in {LAST_GOOD}", "git pull --ff-only"]
    redeploy.append(f"{compose} up -d --build")
    shown.append(f"{name} up -d --build")
    app.scripts["redeploy"] = _script(redeploy, f"Redeploys the whole app {project.name}.")
    app.commands["redeploy"] = shown

    if git is not None:
        rollback = [
            f"cd {folder}",
            f'[ -f {LAST_GOOD} ] || {{ echo "no earlier version is known: redeploy once through WatchDog first" >&2; exit 2; }}',
            f'PREV="$(cat {LAST_GOOD})"',
            'git checkout --detach "$PREV"',
            f"{compose} up -d --build",
        ]
        app.scripts["rollback"] = _script(rollback, f"Rolls the whole app {project.name} back to the version that was running before the last redeploy.")
        app.commands["rollback"] = [f"git checkout --detach <the commit remembered in {LAST_GOOD}>", f"{name} up -d --build"]

    runbooks = [app]
    for service, container in sorted(project.services.items()):
        one = Runbook(target=container, kind="service", project=project.name, owner=project.owner, verify=[])
        one.scripts["redeploy"] = _script([f"cd {folder}", f"{compose} up -d --build {shlex.quote(service)}"], f"Rebuilds and restarts the service {service} of {project.name}.")
        one.commands["redeploy"] = [f"{name} up -d --build {service}"]
        runbooks.append(one)
    return runbooks


def sudo_lines(runbooks: list[Runbook], runbook_dir: str = RUNBOOK_DIR, service_user: str = SERVICE_USER) -> list[str]:
    """One line per owner: the collector's user may run exactly these scripts, as that owner, with no password. No wildcards."""
    by_owner: dict[str, list[str]] = {}
    for rb in runbooks:
        if rb.owner == "root" or not USER_OK.fullmatch(rb.owner):
            continue
        for kind in rb.scripts:
            by_owner.setdefault(rb.owner, []).append(script_path(rb, kind, runbook_dir))
    return [f"{service_user} ALL=({owner}) NOPASSWD: {', '.join(sorted(paths))}" for owner, paths in sorted(by_owner.items())]


def script_path(rb: Runbook, kind: str, runbook_dir: str = RUNBOOK_DIR) -> str:
    return f"{runbook_dir}/{rb.target}-{kind}.sh"


def deploy_entries(runbooks: list[Runbook], sudo: str, runbook_dir: str = RUNBOOK_DIR) -> dict[str, Any]:
    """The deploy file the collector already understands (see deploy.py): the program is `sudo -n -u <owner> <script>` or the script itself."""
    entries: dict[str, Any] = {}
    for rb in runbooks:
        entry: dict[str, Any] = {"timeout_sec": TIMEOUT_SEC}
        for kind in rb.scripts:
            path = script_path(rb, kind, runbook_dir)
            entry[kind] = [path] if rb.owner == "root" else [sudo, "-n", "-u", rb.owner, path]
        if rb.verify:
            entry["verify"] = rb.verify
        entries[rb.target] = entry
    return entries


def describe(runbooks: list[Runbook], projects: list[Project]) -> dict[str, Any]:
    """What is saved and shown to the owner: names and the commands in words. Folder NAMES only, never a full path."""
    return {
        "projects": [
            {
                "name": p.name, "folder": os.path.basename(p.folder), "owner": p.owner, "services": sorted(p.services),
                "git": {"branch": p.git.branch, "commit": p.git.commit[:8], "dirty": p.git.dirty} if p.git else None,
            }
            for p in projects
        ],
        "runbooks": [
            {"target": rb.target, "kind": rb.kind, "actions": sorted(rb.scripts), "commands": rb.commands, "project": rb.project, "verify": rb.verify}
            for rb in runbooks
        ],
    }


def learn(containers: Any, names: list[str], run: Run = run_program, docker: str | None = None, plugin: bool | None = None,
          exists: Callable[[str], bool] = os.path.isdir, owner: Callable[[str], str] = owner_of) -> tuple[list[Project], list[Runbook]]:
    docker = docker or shutil.which("docker") or "/usr/bin/docker"
    if plugin is None:
        plugin = run([docker, "compose", "version"])[0] == 0
    compose_prog = (docker, "compose") if plugin else (shutil.which("docker-compose") or "/usr/bin/docker-compose",)
    projects = discover_projects(containers, names, run, exists, owner)
    runbooks = [rb for p in projects for rb in plan_runbooks(p, compose_prog)]
    return projects, runbooks


# ---- writing (root only)

def apply(projects: list[Project], runbooks: list[Runbook], *, runbook_dir: str = RUNBOOK_DIR, profile_path: str = PROFILE_PATH, deploy_path: str = DEPLOY_PATH,
          sudoers_path: str = SUDOERS_PATH, sudo: str | None = None, is_root: Callable[[], bool] = lambda: os.geteuid() == 0,
          run: Run = run_program, chown: bool = True) -> dict[str, Any]:
    """Write the scripts, the deploy file, the sudoers file and the profile. Refuses to do anything unless it is running as root."""
    if not is_root():
        raise PermissionError("only root may write the runbooks: run the install command with sudo")
    sudo = sudo or shutil.which("sudo") or "/usr/bin/sudo"
    for directory in (runbook_dir, os.path.dirname(profile_path), os.path.dirname(deploy_path)):
        os.makedirs(directory, mode=0o755, exist_ok=True)
    # Old generated scripts are removed first, so a runbook that no longer exists cannot be run any more.
    for name in os.listdir(runbook_dir):
        if name.endswith(".sh"):
            os.remove(os.path.join(runbook_dir, name))
    for rb in runbooks:
        for kind, text in rb.scripts.items():
            path = script_path(rb, kind, runbook_dir)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.chmod(path, 0o755)  # nobody but root can change it
            if chown:
                os.chown(path, 0, 0)
    deploy_text = json.dumps(deploy_entries(runbooks, sudo, runbook_dir), indent=2)
    for path, text, mode in ((deploy_path, deploy_text, 0o644), (profile_path, json.dumps(describe(runbooks=runbooks, projects=projects), indent=2), 0o644)):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        os.chmod(path, mode)
    lines = sudo_lines(runbooks, runbook_dir)
    if lines:
        temp = sudoers_path + ".new"
        with open(temp, "w", encoding="utf-8") as handle:
            handle.write("# Written by WatchDog: the collector may run these generated scripts, as the owner of each project, and nothing else.\n" + "\n".join(lines) + "\n")
        os.chmod(temp, 0o440)
        if run(["visudo", "-cf", temp])[0] != 0:
            os.chmod(temp, 0o600)
            os.remove(temp)
            raise ValueError("the sudoers file did not pass visudo, so it was not installed")
        os.replace(temp, sudoers_path)
    elif os.path.exists(sudoers_path):
        os.remove(sudoers_path)
    return {"scripts": sum(len(rb.scripts) for rb in runbooks), "runbooks": len(runbooks), "sudoers_lines": len(lines)}


# ---- reporting to the dashboard

REPORT_EVERY_SEC = 6 * 3600


def read_report(profile_path: str = PROFILE_PATH) -> dict[str, Any] | None:
    """The saved profile as the payload part, or None when there is none."""
    try:
        with open(profile_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("runbooks"), list) or not data["runbooks"]:
        return None
    return {"projects": data.get("projects") or [], "runbooks": data["runbooks"]}


class RunbooksReporter:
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
        except Exception:  # noqa: BLE001 - reading the saved profile must never cost a sample
            log.exception("could not read the saved profile")
            return None


def main(argv: list[str] | None = None) -> int:
    """`python -m collector.profile` shows what would be learned; `--apply` (as root) writes it."""
    from collector.main import build_docker  # imported here: the settings need a token, this only needs Docker
    from collector.actions import ShowAll

    args = argv if argv is not None else sys.argv[1:]
    apply_it = "--apply" in args
    docker = ShowAll(build_docker(type("S", (), {"docker_url": "", "docker_socket": "/var/run/docker.sock"})()))
    try:
        names = docker.list_monitored()
    except Exception as exc:  # noqa: BLE001
        print(f"Docker could not be read: {type(exc).__name__}")
        return 1
    projects, runbooks = learn(docker, names)
    if not projects:
        print("No Docker Compose project was found among the running containers, so there is nothing to learn.")
        return 0
    for rb in runbooks:
        for kind in sorted(rb.scripts):
            print(f"{rb.target}: {kind}")
            for line in rb.commands[kind]:
                print(f"    {line}")
    if not apply_it:
        print("\nNothing was written. Run with --apply (as root) to write it.")
        return 0
    try:
        done = apply(projects, runbooks)
    except (PermissionError, ValueError, OSError) as exc:
        print(f"Could not write the runbooks: {exc}")
        return 1
    print(f"\nWritten: {done['runbooks']} runbooks ({done['scripts']} scripts). Deploy file: {DEPLOY_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
