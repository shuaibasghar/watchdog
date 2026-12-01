"""What a redeploy or a rollback runs: the owner's own commands, written on this server.

The API only ever sends a NAME ("redeploy web"). It never sends a command, a path or an option. What runs is decided by a
JSON file the owner writes on this machine (DEPLOY_CONFIG), so nobody who can only reach the API, or the model, can make
this collector run anything of their own. The file looks like this:

    {
      "web": {
        "redeploy": ["/srv/shop/deploy.sh"],
        "rollback": ["/srv/shop/rollback.sh"],
        "timeout_sec": 600
      }
    }

The keys are container or PM2 process names (the same names the dashboard allows). Each command is a list: the program
first, then its arguments. It is run as given, never through a shell, so there is no quoting, no `&&`, no `$(...)`.

Checked every time (the file is read again on every command, so an edit needs no restart):
- the file itself must not be writable by everybody, and every entry must be well formed. A bad entry is skipped and named
  in the answer; the good ones still work;
- the program must be an absolute path to an existing file the collector may run, not writable by everybody;
- the command gets a clean environment (a fixed PATH and two names), never the collector's own settings or token.
"""

import json
import logging
import os
import re
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
KINDS = ("redeploy", "rollback")
MIN_TIMEOUT_SEC = 10
DEFAULT_TIMEOUT_SEC = 600
MAX_TIMEOUT_SEC = 1200  # the API gives a deploy longer than this before it calls it lost (see DEPLOY_RUN_TIMEOUT)
MAX_ARGUMENTS = 20
MAX_VERIFY = 40
MAX_ARGUMENT_LENGTH = 500
MAX_FILE_BYTES = 64 * 1024
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
OUTPUT_TAIL = 100  # characters of the command's output that go into an error message


class DeployConfigError(Exception):
    """The deploy file cannot be used at all (missing, unreadable, not JSON, or writable by everybody)."""


@dataclass(frozen=True)
class Entry:
    redeploy: tuple[str, ...] | None = None
    rollback: tuple[str, ...] | None = None
    timeout_sec: int = DEFAULT_TIMEOUT_SEC
    # An entry for a WHOLE APP (several containers) rather than one container: the containers that must be running again afterwards.
    # Without it the entry is for the container or process of that name.
    verify: tuple[str, ...] = ()

    def command(self, kind: str) -> tuple[str, ...] | None:
        return self.redeploy if kind == "redeploy" else self.rollback


@dataclass
class DeployConfig:
    entries: dict[str, Entry] = field(default_factory=dict)
    # target -> what is wrong with its entry, so the answer can say why it was refused
    problems: dict[str, str] = field(default_factory=dict)


def _world_writable(path: str) -> bool:
    if os.name != "posix":
        return False
    return bool(os.stat(path).st_mode & stat.S_IWOTH)


def _program_problem(argv: tuple[str, ...]) -> str | None:
    program = argv[0]
    if not os.path.isabs(program):
        return f"the program {program!r} must be an absolute path"
    if not os.path.isfile(program):
        return f"the program {program} does not exist"
    if not os.access(program, os.X_OK):
        return f"the program {program} cannot be run by this user"
    if _world_writable(program):
        return f"the program {program} can be changed by anybody on this machine"
    return None


def _argv(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{what} must be a list: the program, then its arguments")
    if len(value) > MAX_ARGUMENTS:
        raise ValueError(f"{what} has more than {MAX_ARGUMENTS} items")
    for item in value:
        if not isinstance(item, str) or not item or "\x00" in item or len(item) > MAX_ARGUMENT_LENGTH:
            raise ValueError(f"{what} must hold only plain, non-empty text")
    argv = tuple(value)
    problem = _program_problem(argv)
    if problem:
        raise ValueError(problem)
    return argv


def _entry(raw: object) -> Entry:
    if not isinstance(raw, dict):
        raise ValueError("an entry must be an object with redeploy and rollback")
    unknown = sorted(set(raw) - {"redeploy", "rollback", "timeout_sec", "verify"})
    if unknown:
        raise ValueError(f"unknown setting {unknown[0]!r} (a typo would silently turn a command off)")
    timeout = raw.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not MIN_TIMEOUT_SEC <= timeout <= MAX_TIMEOUT_SEC:
        raise ValueError(f"timeout_sec must be a whole number from {MIN_TIMEOUT_SEC} to {MAX_TIMEOUT_SEC}")
    verify = raw.get("verify", [])
    if not isinstance(verify, list) or len(verify) > MAX_VERIFY or not all(isinstance(v, str) and NAME_PATTERN.fullmatch(v) for v in verify):
        raise ValueError(f"verify must be a list of up to {MAX_VERIFY} plain container names")
    entry = Entry(
        redeploy=_argv(raw["redeploy"], "redeploy") if "redeploy" in raw else None,
        rollback=_argv(raw["rollback"], "rollback") if "rollback" in raw else None,
        timeout_sec=timeout,
        verify=tuple(verify),
    )
    if entry.redeploy is None and entry.rollback is None:
        raise ValueError("an entry needs a redeploy or a rollback command")
    return entry


def load(path: str) -> DeployConfig:
    """Read the deploy file. Raises DeployConfigError when it cannot be used at all."""
    if not path:
        raise DeployConfigError("this collector has no deploy file (DEPLOY_CONFIG is empty), so it cannot redeploy or roll back")
    try:
        if _world_writable(path):
            raise DeployConfigError("the deploy file can be changed by anybody on this machine, so it is not used")
        if os.path.getsize(path) > MAX_FILE_BYTES:
            raise DeployConfigError("the deploy file is too big")
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except DeployConfigError:
        raise
    except FileNotFoundError as exc:
        raise DeployConfigError("the deploy file does not exist") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise DeployConfigError(f"the deploy file cannot be read ({type(exc).__name__})") from exc
    except ValueError as exc:
        raise DeployConfigError("the deploy file is not valid JSON") from exc
    if not isinstance(data, dict):
        raise DeployConfigError("the deploy file must be an object with one entry per container or process")

    config = DeployConfig()
    for name, raw in data.items():
        if not NAME_PATTERN.fullmatch(name):
            config.problems[name[:63]] = "that is not a plain container or process name"
            continue
        try:
            config.entries[name] = _entry(raw)
        except ValueError as exc:
            config.problems[name] = str(exc)
    return config


def clean_env(action: str, target: str) -> dict[str, str]:
    """What a deploy command can see: a fixed PATH and two names. Never the collector's token or settings."""
    env = {"PATH": SAFE_PATH, "LANG": "C.UTF-8", "WATCHDOG_ACTION": action, "WATCHDOG_TARGET": target}
    if os.name == "nt":  # Windows programs do not start without these
        for key in ("SYSTEMROOT", "PATHEXT", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
        env["PATH"] = os.environ.get("PATH", "")
    return env


def run_command(argv: tuple[str, ...], timeout: float, env: dict[str, str]) -> tuple[int, str]:
    """Run it, wait, return (exit code, the end of its output). Never through a shell, never with input."""
    try:
        done = subprocess.run(  # noqa: S603
            list(argv), capture_output=True, text=True, errors="replace", timeout=timeout,
            shell=False, check=False, stdin=subprocess.DEVNULL, env=env,
        )
    except FileNotFoundError:
        return 127, "the program was not found"
    except PermissionError:
        return 126, "the program could not be run (permission denied)"
    except subprocess.TimeoutExpired:
        return 124, f"it took longer than {timeout:.0f} s and was stopped"
    except OSError as exc:
        return 126, f"it could not be started ({type(exc).__name__})"
    return done.returncode, (done.stdout or "") + (done.stderr or "")
