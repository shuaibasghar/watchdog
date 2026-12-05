"""Runs what the owner approved word for word: a shell command, or a change to one file.

Full control, on purpose: the owner asked for it. The safety is the approval before it, not a list here: the API sends these only
after the owner replied "approve CODE" to a message that showed the exact command or change. The command runs as the collector's
user (root when installed with the install command). What comes back is cut and has secrets replaced before it leaves the server.
"""

import difflib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable

from collector.redact import redact

COMMAND_TIMEOUT_SEC = 600
MAX_OUTPUT_CHARS = 6000
MAX_FILE_BYTES = 2_000_000
MAX_DIFF_LINES = 80
BACKUP_SUFFIX = ".watchdog-bak"

Runner = Callable[[str, float], tuple[int, str]]


def _shell(command: str, timeout: float) -> tuple[int, str]:
    """Run through /bin/sh, stdout and stderr together. A command that runs too long is stopped."""
    try:
        done = subprocess.run(
            ["/bin/sh", "-c", command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else ""
        return 124, out + f"\n(stopped: it ran longer than {timeout:.0f} s)"
    return done.returncode, done.stdout.decode("utf-8", "replace")


def clean_output(text: str) -> str:
    """Secrets replaced line by line, and the END kept when it is long (that is where the result or the error is)."""
    lines = [redact(line) for line in text.replace("\r", "").splitlines()]
    shown = "\n".join(lines).strip()
    if len(shown) > MAX_OUTPUT_CHARS:
        shown = "...(start cut)\n" + shown[-MAX_OUTPUT_CHARS:]
    return shown or "(no output)"


def run_command(command: str, runner: Runner = _shell, timeout: float = COMMAND_TIMEOUT_SEC) -> tuple[bool, str]:
    """(ok, text): ok when the exit code is 0. The text has the exit code and the output."""
    code, out = runner(command, timeout)
    return code == 0, f"exit code {code}\n{clean_output(out)}"


class FileChangeError(Exception):
    """The change could not be made; the message is safe to show."""


def _diff(path: str, before: str, after: str) -> str:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"{path} (before)", f"{path} (after)", lineterm="", n=2))
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"...({len(lines) - MAX_DIFF_LINES} more diff lines)"]
    return clean_output("\n".join(lines)) if lines else "(no difference)"


def write_file(params: dict) -> str:
    """Make the change and say what changed. A copy of the old file is kept next to it as <name>.watchdog-bak."""
    path = params.get("path")
    if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path:
        raise FileChangeError("the path must be a full path starting with /")
    path = os.path.normpath(path)
    exists = os.path.isfile(path)
    if os.path.isdir(path):
        raise FileChangeError(f"{path} is a folder, not a file")
    before = ""
    if exists:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            raise FileChangeError(f"{path} is too big to change this way")
        with open(path, "rb") as handle:
            raw = handle.read()
        if b"\x00" in raw[:4000]:
            raise FileChangeError(f"{path} is not a text file")
        before = raw.decode("utf-8", "replace")

    if "old" in params:
        old, new = params.get("old"), params.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            raise FileChangeError("old and new must be texts")
        if not exists:
            raise FileChangeError(f"{path} does not exist")
        found = before.count(old)
        if found != 1:
            raise FileChangeError(f"the text to replace was found {found} times in {path} (it must be found exactly once); nothing was changed")
        after = before.replace(old, new, 1)
    else:
        after = params.get("content")
        if not isinstance(after, str):
            raise FileChangeError("content must be a text")

    folder = os.path.dirname(path) or "/"
    if not os.path.isdir(folder):
        raise FileChangeError(f"the folder {folder} does not exist")
    backup = ""
    if exists:
        backup = path + BACKUP_SUFFIX
        shutil.copy2(path, backup)
    # Written next to the file and then moved over it, so the file is never half written. Its mode and owner are kept.
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".watchdog-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(after.encode("utf-8"))
        if exists:
            stat = os.stat(path)
            os.chmod(temp, stat.st_mode & 0o7777)
            try:
                os.chown(temp, stat.st_uid, stat.st_gid)
            except (PermissionError, AttributeError):
                pass  # not root: the file then belongs to the collector's user
        os.replace(temp, path)
    except Exception:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
    head = f"Changed {path}" + (f" (the old file is kept as {backup})" if backup else " (a new file)")
    return f"{head}\n{_diff(path, before, after)}"
