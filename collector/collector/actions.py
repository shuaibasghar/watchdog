"""Runs an approved action on this server, and checks that it worked.

The collector has full control: any container or PM2 process on the server can be restarted, stopped or started, and the owner can
have any command run (run_command) or any file changed (write_file). There is no allowlist and no label to set: what runs is only
what the owner approved, word for word, in WhatsApp or the dashboard. The collector still checks the action name, the target's
form and the shape of the parameters before it runs anything.

Nothing here goes through a shell. Docker is driven through its HTTP API (ideally a socket proxy) or the
`docker` program with a fixed argument list, PM2 through `pm2` with a fixed argument list. A name that
starts with a letter or digit can never be read as an option.

A restart is only reported as a success after it was checked: the container (or process) is running again
and the site answers. Anything less is reported as a failure with the reason, so the owner is never told
"done" about a site that is still down.
"""

import json
import logging
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from collector import deploy as deploys
from collector import freeform
from collector.redact import clean_line
from collector.site_check import SiteCheck, check_site

log = logging.getLogger(__name__)

# The only names an action can have. Redeploy and rollback run the owner's own commands from the deploy file (deploy.py).
ACTIONS = (
    "restart_container", "restart_pm2_process", "redeploy", "rollback",
    "stop_container", "start_container", "stop_pm2_process", "start_pm2_process",
    "run_command", "write_file",
)
SUPPORTED = ACTIONS
DEPLOY_ACTIONS = ("redeploy", "rollback")
# These two carry what they do in params (the command, or the file and the change), exactly as the owner approved it.
FREE_ACTIONS = ("run_command", "write_file")

# Letters, digits, underscore, dot and dash, starting with a letter or digit: never an option, a path or shell text.
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
ALLOW_LABEL = "watchdog.allow"
# Containers with either label are reported to the dashboard. Only the first lets an action touch them.
MONITOR_LABELS = ("watchdog.monitor=true", "watchdog.allow=true")

DOCKER_TIMEOUT_SEC = 40.0  # a restart waits up to 10 s for the container to stop
RESTART_GRACE_SEC = 10
PM2_TIMEOUT_SEC = 60
MAX_ERROR_TEXT = 400  # the API takes up to 10,000; this keeps a failure readable on WhatsApp


@dataclass(frozen=True)
class Command:
    id: str
    action: str
    target: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    output: str = ""
    error: str | None = None


class ActionRefused(Exception):
    """The collector will not run this, whatever the API said."""


class ActionFailed(Exception):
    """The collector tried, and the server did not do it."""


def _short(text: str) -> str:
    return " ".join(str(text).split())[:MAX_ERROR_TEXT]


# ---- Docker

@dataclass(frozen=True)
class ContainerInfo:
    labels: dict[str, str]
    running: bool
    restarting: bool
    health: str | None  # healthy, unhealthy, starting, or None when the image has no health check
    name: str = ""
    started_at: str | None = None  # when it last started (ISO text from Docker)
    restart_count: int = 0
    image: str = ""  # the image name Docker was started from, such as nginx:1.27


def parse_inspect(data: Any) -> ContainerInfo:
    """A ContainerInfo from the JSON of `docker inspect` (the same shape from the API and the program)."""
    item = data[0] if isinstance(data, list) and data else data
    if not isinstance(item, dict):
        raise ActionFailed("Docker gave an answer that could not be read.")
    labels = (item.get("Config") or {}).get("Labels") or {}
    state = item.get("State") or {}
    health = (state.get("Health") or {}).get("Status")
    return ContainerInfo(
        labels={str(k): str(v) for k, v in labels.items()} if isinstance(labels, dict) else {},
        running=bool(state.get("Running")),
        restarting=bool(state.get("Restarting")),
        health=str(health) if health else None,
        name=str(item.get("Name") or "").lstrip("/"),
        started_at=state.get("StartedAt") if isinstance(state.get("StartedAt"), str) else None,
        restart_count=item.get("RestartCount") if isinstance(item.get("RestartCount"), int) else 0,
        image=str((item.get("Config") or {}).get("Image") or ""),
    )


class ContainerRuntime(Protocol):
    def inspect(self, name: str) -> ContainerInfo | None: ...  # None: there is no such container

    def restart(self, name: str) -> None: ...

    def stop(self, name: str) -> None: ...

    def start(self, name: str) -> None: ...

    def list_monitored(self) -> list[str]: ...  # names of containers labelled watchdog.monitor=true or watchdog.allow=true

    def list_all(self) -> list[str]: ...  # names of every container, running or not

    def logs(self, name: str, since: datetime, tail: int) -> str: ...  # text with an RFC 3339 time in front of each line


class ShowAll:
    """The same Docker, but listing EVERY container instead of only the labelled ones.

    Used for what is reported (names, state, error lines). It changes nothing about actions: those get the plain runtime, and a
    restart still needs the label watchdog.allow=true on the container."""

    def __init__(self, inner: "ContainerRuntime"):
        self._inner = inner

    def inspect(self, name: str) -> ContainerInfo | None:
        return self._inner.inspect(name)

    def restart(self, name: str) -> None:
        raise ActionRefused("this view of Docker is for reporting only")

    def stop(self, name: str) -> None:
        raise ActionRefused("this view of Docker is for reporting only")

    def start(self, name: str) -> None:
        raise ActionRefused("this view of Docker is for reporting only")

    def list_monitored(self) -> list[str]:
        return self._inner.list_all()

    def list_all(self) -> list[str]:
        return self._inner.list_all()

    def logs(self, name: str, since: datetime, tail: int) -> str:
        return self._inner.logs(name, since, tail)


class DockerApi:
    """Docker's HTTP API: through a socket proxy (DOCKER_URL) or the local socket. A proxy that only allows
    the calls below is the safe way to give a container access to Docker."""

    def __init__(self, base_url: str = "", socket_path: str = "/var/run/docker.sock", client: httpx.Client | None = None):
        if client is not None:
            self._client = client
        elif base_url:
            self._client = httpx.Client(base_url=base_url, timeout=DOCKER_TIMEOUT_SEC)
        else:
            self._client = httpx.Client(base_url="http://docker", transport=httpx.HTTPTransport(uds=socket_path), timeout=DOCKER_TIMEOUT_SEC)

    @property
    def http(self) -> httpx.Client:
        """The client itself, for the live reads (probes.py), which only make GET calls."""
        return self._client

    def inspect(self, name: str) -> ContainerInfo | None:
        response = self._client.get(f"/containers/{quote(name, safe='')}/json")
        if response.status_code == 404:
            return None
        if not response.is_success:
            raise ActionFailed(f"Docker answered HTTP {response.status_code}.")
        return parse_inspect(response.json())

    def list_monitored(self) -> list[str]:
        names: list[str] = []
        for label in MONITOR_LABELS:
            response = self._client.get("/containers/json", params={"all": "1", "filters": json.dumps({"label": [label]})})
            if not response.is_success:
                raise ActionFailed(f"Docker answered HTTP {response.status_code} to the list.")
            for item in response.json():
                for raw in (item.get("Names") or [])[:1]:
                    names.append(str(raw).lstrip("/"))
        return list(dict.fromkeys(names))

    def list_all(self) -> list[str]:
        response = self._client.get("/containers/json", params={"all": "1"})
        if not response.is_success:
            raise ActionFailed(f"Docker answered HTTP {response.status_code} to the list.")
        names = [str(raw).lstrip("/") for item in response.json() for raw in (item.get("Names") or [])[:1]]
        return list(dict.fromkeys(names))

    def logs(self, name: str, since: datetime, tail: int) -> str:
        response = self._client.get(
            f"/containers/{quote(name, safe='')}/logs",
            params={"stdout": "1", "stderr": "1", "timestamps": "1", "since": int(since.timestamp()), "tail": tail},
        )
        if response.status_code == 404:
            return ""
        if not response.is_success:
            raise ActionFailed(f"Docker answered HTTP {response.status_code} to the logs.")
        return demux_logs(response.content)

    def restart(self, name: str) -> None:
        response = self._client.post(f"/containers/{quote(name, safe='')}/restart", params={"t": RESTART_GRACE_SEC})
        if response.status_code == 404:
            raise ActionFailed("There is no such container.")
        if response.status_code != 204:
            raise ActionFailed(f"Docker answered HTTP {response.status_code} to the restart.")

    def stop(self, name: str) -> None:
        response = self._client.post(f"/containers/{quote(name, safe='')}/stop", params={"t": RESTART_GRACE_SEC})
        if response.status_code == 404:
            raise ActionFailed("There is no such container.")
        if response.status_code not in (204, 304):  # 304: it was already stopped
            raise ActionFailed(f"Docker answered HTTP {response.status_code} to the stop.")

    def start(self, name: str) -> None:
        response = self._client.post(f"/containers/{quote(name, safe='')}/start")
        if response.status_code == 404:
            raise ActionFailed("There is no such container.")
        if response.status_code not in (204, 304):  # 304: it was already running
            raise ActionFailed(f"Docker answered HTTP {response.status_code} to the start.")


def demux_logs(data: bytes) -> str:
    """Docker sends the output of a container without a terminal as frames: 8 bytes (stream, 0, 0, 0, size) and the text.
    A container with a terminal sends plain text. Anything that does not parse as frames from the start is read as text."""
    parts: list[bytes] = []
    i = 0
    while i < len(data):
        if i + 8 > len(data) or data[i] not in (0, 1, 2) or data[i + 1 : i + 4] != b"\x00\x00\x00":
            return data.decode("utf-8", errors="replace")
        size = int.from_bytes(data[i + 4 : i + 8], "big")
        if i + 8 + size > len(data):
            return data.decode("utf-8", errors="replace")
        parts.append(data[i + 8 : i + 8 + size])
        i += 8 + size
    return b"".join(parts).decode("utf-8", errors="replace")


Runner = Callable[[list[str], float], "tuple[int, str]"]


def run_program(args: list[str], timeout: float) -> tuple[int, str]:
    """Run a program with a fixed argument list. Never through a shell."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, shell=False, check=False)  # noqa: S603
    except FileNotFoundError:
        return 127, f"{args[0]} is not installed or not on the PATH"
    except subprocess.TimeoutExpired:
        return 124, f"{args[0]} took longer than {timeout:.0f} s"
    return done.returncode, done.stdout if done.returncode == 0 else (done.stderr or done.stdout)


def run_program_merged(args: list[str], timeout: float) -> tuple[int, str]:
    """Like run_program, but the program's error output is part of the text (`docker logs` writes a container's stderr there)."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, shell=False, check=False)  # noqa: S603
    except FileNotFoundError:
        return 127, f"{args[0]} is not installed or not on the PATH"
    except subprocess.TimeoutExpired:
        return 124, f"{args[0]} took longer than {timeout:.0f} s"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


class DockerCli:
    """The `docker` program, for a machine where the HTTP API is not set up (a laptop, for example)."""

    def __init__(self, runner: Runner = run_program, merged_runner: Runner = run_program_merged):
        self._run = runner
        self._run_merged = merged_runner

    def logs(self, name: str, since: datetime, tail: int) -> str:
        code, out = self._run_merged(["docker", "logs", "--timestamps", "--since", str(int(since.timestamp())), "--tail", str(tail), name], 20)
        if code != 0:
            if "no such" in out.lower():
                return ""
            raise ActionFailed(f"docker logs failed: {_short(out)}")
        return out

    def inspect(self, name: str) -> ContainerInfo | None:
        code, out = self._run(["docker", "inspect", name], 20)
        if code != 0:
            if "no such" in out.lower():
                return None
            raise ActionFailed(f"docker inspect failed: {_short(out)}")
        try:
            return parse_inspect(json.loads(out))
        except json.JSONDecodeError as exc:
            raise ActionFailed("docker inspect gave an answer that could not be read.") from exc

    def list_monitored(self) -> list[str]:
        names: list[str] = []
        for label in MONITOR_LABELS:
            code, out = self._run(["docker", "ps", "-a", "--filter", f"label={label}", "--format", "{{.Names}}"], 20)
            if code != 0:
                raise ActionFailed(f"docker ps failed: {_short(out)}")
            names.extend(line.strip() for line in out.splitlines() if line.strip())
        return list(dict.fromkeys(names))

    def list_all(self) -> list[str]:
        code, out = self._run(["docker", "ps", "-a", "--format", "{{.Names}}"], 20)
        if code != 0:
            raise ActionFailed(f"docker ps failed: {_short(out)}")
        return list(dict.fromkeys(line.strip() for line in out.splitlines() if line.strip()))

    def restart(self, name: str) -> None:
        code, out = self._run(["docker", "restart", "-t", str(RESTART_GRACE_SEC), name], DOCKER_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"docker restart failed: {_short(out)}")

    def stop(self, name: str) -> None:
        code, out = self._run(["docker", "stop", "-t", str(RESTART_GRACE_SEC), name], DOCKER_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"docker stop failed: {_short(out)}")

    def start(self, name: str) -> None:
        code, out = self._run(["docker", "start", name], DOCKER_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"docker start failed: {_short(out)}")


# ---- PM2

def _json_list(out: str) -> list[Any]:
    """The JSON array in pm2's output. pm2 may print notices first, and they look like "[PM2] Spawning PM2 daemon",
    so each line that starts with "[" is tried until one parses."""
    starts = [m.start() for m in re.finditer(r"^\[", out, re.MULTILINE)]
    if not starts:
        return []
    for start in starts:
        try:
            parsed = json.loads(out[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            return parsed
    raise ActionFailed("pm2 gave an answer that could not be read.")


@dataclass(frozen=True)
class Pm2Process:
    status: str
    started_ms: float | None = None  # when it started, in milliseconds since 1970 (pm2's pm_uptime)
    restarts: int = 0


class Pm2:
    def __init__(self, runner: Runner = run_program):
        self._run = runner

    def processes(self) -> dict[str, "Pm2Process"]:
        """Every PM2 process by name: status (online, stopped, errored...), when it started and how often it restarted."""
        code, out = self._run(["pm2", "jlist"], 20)
        if code != 0:
            raise ActionFailed(f"pm2 jlist failed: {_short(out)}")
        found: dict[str, Pm2Process] = {}
        for item in _json_list(out):
            if not isinstance(item, dict) or not item.get("name"):
                continue
            env = item.get("pm2_env") or {}
            started = env.get("pm_uptime")
            restarts = env.get("restart_time")
            found[str(item["name"])] = Pm2Process(
                status=str(env.get("status", "unknown")),
                started_ms=started if isinstance(started, (int, float)) else None,
                restarts=restarts if isinstance(restarts, int) else 0,
            )
        return found

    def statuses(self) -> dict[str, str]:
        """Process name to status (online, stopped, errored...)."""
        return {name: p.status for name, p in self.processes().items()}

    def restart(self, name: str) -> None:
        code, out = self._run(["pm2", "restart", name], PM2_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"pm2 restart failed: {_short(out)}")

    def stop(self, name: str) -> None:
        code, out = self._run(["pm2", "stop", name], PM2_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"pm2 stop failed: {_short(out)}")

    def start(self, name: str) -> None:
        # The process is already in PM2's list (checked before), so this starts it again by name with its saved settings.
        code, out = self._run(["pm2", "start", name], PM2_TIMEOUT_SEC)
        if code != 0:
            raise ActionFailed(f"pm2 start failed: {_short(out)}")


# ---- the executor

def describe_check(check: SiteCheck) -> str:
    """The last answer of the site, in words: "last answer: HTTP 502" or "last try: timeout"."""
    if check.http_status is not None:
        return f"last answer: HTTP {check.http_status}"
    return f"last try: {check.error_kind or 'no answer'}"


def site_hint(check: SiteCheck | None) -> str:
    """What the last answer usually means, so the owner knows where to look."""
    if check is None:
        return ""
    if check.http_status in (502, 503, 504):
        return " The web server in front cannot reach the app: it is not listening yet, or the proxy (nginx, Caddy) still points at the old containers. Restart the proxy's container."
    if check.error_kind in ("refused", "timeout"):
        return " Nothing answers on the site's address: check that the web server's container is running and its port is published."
    return ""


class Executor:
    def __init__(
        self,
        *,
        containers: ContainerRuntime,
        pm2: Pm2,
        pm2_allowlist: set[str] | frozenset[str],
        site_url: str,
        verify_sec: float = 60,
        site_check: Callable[[str], SiteCheck] = check_site,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        deploy_config: str = "",
        deploy_verify_sec: float = 180,
        deploy_runner: Callable[[tuple[str, ...], float, dict[str, str]], tuple[int, str]] = deploys.run_command,
        shell_runner: freeform.Runner | None = None,
    ):
        # pm2_allowlist is kept for the callers but no longer limits anything: the owner's approval is the check.
        self._containers, self._pm2, self._pm2_allowlist = containers, pm2, pm2_allowlist
        self._shell_runner = shell_runner
        self._site_url, self._verify_sec = site_url, verify_sec
        self._deploy_config, self._deploy_verify_sec, self._deploy_runner = deploy_config, deploy_verify_sec, deploy_runner
        self._site_check, self._clock, self._sleep = site_check, clock, sleep

    def run(self, command: Command) -> ActionResult:
        """Check, run and verify one command. Never raises: every outcome is an ActionResult."""
        try:
            self._validate(command)
            if command.action == "run_command":
                ok, text = freeform.run_command(command.params["command"], **({"runner": self._shell_runner} if self._shell_runner else {}))
                return ActionResult(True, output=text) if ok else ActionResult(False, error=f"The command failed: {text}")
            if command.action == "write_file":
                try:
                    return ActionResult(True, output=freeform.write_file(command.params))
                except freeform.FileChangeError as exc:
                    return ActionResult(False, error=f"The file was not changed: {exc}")
                except OSError as exc:
                    return ActionResult(False, error=f"The file was not changed: {exc.strerror or type(exc).__name__}")
            if command.action in DEPLOY_ACTIONS:
                return self._deploy(command)
            if command.action == "restart_container":
                return self._restart_container(command.target)
            if command.action in ("stop_container", "start_container"):
                return self._stop_or_start_container(command.action, command.target)
            if command.action in ("stop_pm2_process", "start_pm2_process"):
                return self._stop_or_start_pm2(command.action, command.target)
            return self._restart_pm2(command.target)
        except ActionRefused as exc:
            log.warning("refused %s %s: %s", command.action, command.target, exc)
            return ActionResult(False, error=f"Refused by the collector: {exc}")
        except (ActionFailed, httpx.HTTPError) as exc:
            log.warning("failed %s %s: %s", command.action, command.target, exc)
            text = _short(exc) if isinstance(exc, ActionFailed) else f"Could not reach Docker ({type(exc).__name__})."
            return ActionResult(False, error=text)
        except Exception:
            log.exception("unexpected error running %s %s", command.action, command.target)
            return ActionResult(False, error="The collector hit an unexpected error. Nothing more was done.")

    # ---- checks

    def _validate(self, command: Command) -> None:
        if command.action not in ACTIONS:
            raise ActionRefused("that action is not on the allowed list")
        if command.action == "run_command":
            if set(command.params) != {"command"} or not isinstance(command.params.get("command"), str) or not command.params["command"].strip():
                raise ActionRefused("run_command needs exactly one parameter: command")
        elif command.action == "write_file":
            if not isinstance(command.params.get("path"), str) or set(command.params) - {"path"} not in ({"content"}, {"old", "new"}):
                raise ActionRefused("write_file needs path, and content or old and new")
        elif command.params:
            raise ActionRefused("actions take no extra parameters")
        if not isinstance(command.target, str) or not NAME_PATTERN.fullmatch(command.target):
            raise ActionRefused("the target is not a plain container or process name")
        if command.action not in SUPPORTED:
            raise ActionRefused(f"{command.action} is not supported by this collector yet")

    # ---- verification

    def _verify(self, deadline: float, ready: Callable[[], bool], what: str, seconds: float | None = None) -> float:
        """Wait until `ready()` is true, up to the deadline. Returns how many seconds it took."""
        started = self._clock()
        while not ready():
            if self._clock() >= deadline:
                raise ActionFailed(f"{what} within {(seconds or self._verify_sec):.0f} s.")
            self._sleep(1)
        return self._clock() - started

    def _site_answers(self, deadline: float, verb: str = "Restarted", seconds: float | None = None) -> SiteCheck:
        """Wait for the site to answer. Returns the answering check."""
        last: list[SiteCheck] = []

        def up() -> bool:
            check = self._site_check(self._site_url)
            last.append(check)
            return bool(check.is_up)

        try:
            self._verify(deadline, up, "The site did not answer")
        except ActionFailed as exc:
            raise ActionFailed(
                f"{verb} and running, but the site is still not answering after {(seconds or self._verify_sec):.0f} s"
                f" ({describe_check(last[-1]) if last else 'it was not checked'}).{site_hint(last[-1] if last else None)}"
            ) from exc
        return last[-1]

    # ---- the two actions

    def _restart_container(self, name: str) -> ActionResult:
        info = self._containers.inspect(name)
        if info is None:
            raise ActionFailed(f"There is no container named {name}.")

        self._containers.restart(name)
        deadline = self._clock() + self._verify_sec

        def running() -> bool:
            now = self._containers.inspect(name)
            return bool(now and now.running and not now.restarting and now.health in (None, "healthy"))

        took = self._verify(deadline, running, f"The container {name} did not come back up")
        return self._finish(f"Restarted container {name}; running again after {took:.0f} s", deadline)

    def _restart_pm2(self, name: str) -> ActionResult:
        if name not in self._pm2.statuses():
            raise ActionFailed(f"There is no PM2 process named {name}.")

        self._pm2.restart(name)
        deadline = self._clock() + self._verify_sec
        took = self._verify(deadline, lambda: self._pm2.statuses().get(name) == "online", f"The process {name} did not come back online")
        return self._finish(f"Restarted PM2 process {name}; online again after {took:.0f} s", deadline)

    # ---- stop and start: the same opt-ins as a restart; the result is checked, and the site is looked at once (not waited for)

    def _site_note(self) -> str:
        try:
            check = self._site_check(self._site_url)
        except Exception:  # noqa: BLE001 - the action itself is done and checked; the site look is only extra information
            return "the site could not be checked"
        if check.is_up:
            return f"the site answers with HTTP {check.http_status}"
        return "the site does not answer right now" + (f" (HTTP {check.http_status})" if check.http_status else "")

    def _stop_or_start_container(self, action: str, name: str) -> ActionResult:
        info = self._containers.inspect(name)
        if info is None:
            raise ActionFailed(f"There is no container named {name}.")
        deadline = self._clock() + self._verify_sec
        if action == "stop_container":
            self._containers.stop(name)

            def stopped() -> bool:
                now = self._containers.inspect(name)
                return bool(now is None or (not now.running and not now.restarting))

            took = self._verify(deadline, stopped, f"The container {name} did not stay stopped (a restart policy may start it again)")
            return ActionResult(True, output=f"Stopped container {name} after {took:.0f} s; {self._site_note()}.")
        self._containers.start(name)

        def running() -> bool:
            now = self._containers.inspect(name)
            return bool(now and now.running and not now.restarting and now.health in (None, "healthy"))

        took = self._verify(deadline, running, f"The container {name} did not come up")
        return ActionResult(True, output=f"Started container {name}; running after {took:.0f} s; {self._site_note()}.")

    def _stop_or_start_pm2(self, action: str, name: str) -> ActionResult:
        if name not in self._pm2.statuses():
            raise ActionFailed(f"There is no PM2 process named {name}.")
        deadline = self._clock() + self._verify_sec
        if action == "stop_pm2_process":
            self._pm2.stop(name)
            took = self._verify(deadline, lambda: self._pm2.statuses().get(name) in ("stopped", None), f"The process {name} did not stop")
            return ActionResult(True, output=f"Stopped PM2 process {name} after {took:.0f} s; {self._site_note()}.")
        self._pm2.start(name)
        took = self._verify(deadline, lambda: self._pm2.statuses().get(name) == "online", f"The process {name} did not come online")
        return ActionResult(True, output=f"Started PM2 process {name}; online after {took:.0f} s; {self._site_note()}.")

    # ---- redeploy and rollback: the owner's own command, then the same checks as a restart

    def _deploy(self, command: Command) -> ActionResult:
        kind, name = command.action, command.target
        try:
            config = deploys.load(self._deploy_config)
        except deploys.DeployConfigError as exc:
            raise ActionRefused(str(exc)) from exc
        if name in config.problems:
            raise ActionRefused(f"the deploy file entry for {name} cannot be used: {config.problems[name]}")
        entry = config.entries.get(name)
        argv = entry.command(kind) if entry else None
        if entry is None or argv is None:
            raise ActionRefused(f"the deploy file has no {kind} command for {name}")

        # A whole-app entry names the containers to check; a single-container entry is checked like a restart, with the same opt-in label.
        runtime = "app" if entry.verify else self._deploy_runtime(name)
        verb = "Redeployed" if kind == "redeploy" else "Rolled back"
        # After a redeploy that did not work, the way back is the owner's rollback command, if there is one.
        hint = " A rollback can be requested." if kind == "redeploy" and entry.rollback is not None else ""

        log.info("running the %s command for %s", kind, name)
        code, text = self._deploy_runner(argv, entry.timeout_sec, deploys.clean_env(kind, name))
        if code != 0:
            raise ActionFailed(f"The {kind} command failed (exit {code}): {self._tail(text)}.{hint}")

        seconds = self._deploy_verify_sec
        deadline = self._clock() + seconds
        try:
            if runtime == "app":

                def all_ready() -> bool:
                    for container in entry.verify:
                        now = self._containers.inspect(container)
                        if not (now and now.running and not now.restarting and now.health in (None, "healthy")):
                            return False
                    return True

                took = self._verify(deadline, all_ready, f"Not every container of {name} came back up", seconds)
            elif runtime == "docker":

                def ready() -> bool:
                    now = self._containers.inspect(name)
                    return bool(now and now.running and not now.restarting and now.health in (None, "healthy"))

                took = self._verify(deadline, ready, f"The container {name} did not come back up", seconds)
            else:
                took = self._verify(deadline, lambda: self._pm2.statuses().get(name) == "online", f"The process {name} did not come back online", seconds)
            return self._finish(f"{verb} {name}; running again after {took:.0f} s", deadline, verb, seconds)
        except ActionFailed as exc:
            raise ActionFailed(f"{exc}{hint}") from exc

    def _deploy_runtime(self, name: str) -> str:
        """Docker or PM2, with the same opt-in as a restart: the label on the container, or the PM2 list on this collector."""
        try:
            info = self._containers.inspect(name)
        except (ActionFailed, httpx.HTTPError, OSError):
            info = None  # no Docker here: it may be a PM2 process
        if info is not None:
            return "docker"
        try:
            if name in self._pm2.statuses():
                return "pm2"
        except (ActionFailed, OSError):
            pass  # no PM2 here
        raise ActionFailed(f"There is no container or PM2 process named {name}.")

    @staticmethod
    def _tail(text: str) -> str:
        """The end of a command's output (that is where the error is), cleaned of secrets, on one line."""
        return clean_line(" ".join(str(text).split())[-deploys.OUTPUT_TAIL:], deploys.OUTPUT_TAIL + 20) or "no output"

    def _finish(self, done: str, deadline: float, verb: str = "Restarted", seconds: float | None = None) -> ActionResult:
        check = self._site_answers(deadline, verb, seconds)
        reply = f"HTTP {check.http_status}" + (f" in {check.response_time_ms} ms" if check.response_time_ms is not None else "")
        return ActionResult(True, output=f"{done}; the site answered with {reply}.")
