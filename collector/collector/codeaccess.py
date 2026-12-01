"""Lets the assistant READ the website's code and configuration when it needs to (to explain an error, to see how the app is wired).

Read only, and narrow on purpose:
- only the project folders the collector already knows (the folders Docker Compose started the containers from, and APP_PATHS);
- only inside those folders: a path that climbs out of one, or reaches out through a symbolic link, is refused;
- never the files that hold secrets (.env, private keys, certificates, .git, credentials, databases) and never a binary or a big file;
- everything it returns is cut to a few kilobytes and has secrets and personal data replaced (the same rules as the log lines).

It runs nothing: no program from the project is started and nothing is written. The request comes from the API (which only asks after the
owner switched "let the assistant read my code" on for the site) and the answer goes back to the API; no path is ever opened because a
person typed it into a shell.
"""

import logging
import os
import re
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from collector.redact import redact

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 200_000
MAX_READ_LINES = 300
MAX_LINE_CHARS = 400
MAX_REPLY_CHARS = 12_000
MAX_LIST = 150
MAX_MATCHES = 25
MAX_SEARCH_FILES = 1500
MAX_QUERY = 80
SKIP_DIRS = {"node_modules", ".git", ".svn", "venv", ".venv", "env", "__pycache__", "site-packages", "dist", "build", ".next", ".cache", "target", "vendor", ".idea", ".vscode"}
# Names that hold secrets or are not source code. Checked on every part of the path.
DENIED_NAME = re.compile(
    r"(?i)^(?:\.env(?:\..*)?|.*\.env|\.git|\.ssh|\.aws|\.gnupg|\.npmrc|\.pypirc|\.netrc|\.htpasswd|id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?|"
    r".*\.(?:pem|key|crt|cer|p12|pfx|jks|keystore|kdbx|sqlite3?|db|dump|bak|sql|gz|zip|tar|tgz|7z|rar|png|jpe?g|gif|ico|pdf|woff2?|ttf|mp[34]|exe|so|bin|pyc)|"
    r".*(?:secret|credential|password|passwd|private)s?(?:\..*)?|docker-compose\.override\.ya?ml\.secret)$"
)
LOCKISH = re.compile(r"(?i)(?:-lock\.json|\.lock|yarn\.lock|pnpm-lock\.yaml)$")  # huge and not interesting to read


# Code writes secrets as  password = 'value',  "apiKey": "value",  DB_PASSWORD=value : the log rules (which expect no quote before the value) miss the
# single-quoted ones, so the value after a secret-looking NAME is hidden here as well. A value that reads another variable is left alone.
_CODE_SECRET = re.compile(
    r"(?i)([\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[\w.-]*)(['\"]?\s*[:=]\s*['\"]?)"
    r"(?!\[secret\]|os\.|process\.|getenv|env\[|config|settings|\$\{|\$[A-Za-z_])[^\s'\",;)]{3,}"
)


def safe_line(line: str) -> str:
    """One line of code or configuration with secrets and personal data replaced."""
    return _CODE_SECRET.sub(lambda m: m.group(1) + m.group(2) + "[secret]", redact(line.replace("	", "    ")))


class Refused(Exception):
    """The request cannot be answered; the message is safe to show."""


def _plain(path: str) -> PurePosixPath:
    if not isinstance(path, str) or len(path) > 300 or "\x00" in path or "\\" in path:
        raise Refused("that path is not allowed")
    pure = PurePosixPath(path.strip().lstrip("/"))
    if ".." in pure.parts:
        raise Refused("a path cannot go up out of the project folder")
    return pure


def _denied(parts: tuple[str, ...]) -> str | None:
    for part in parts:
        if DENIED_NAME.match(part):
            return f"{part} is not shown: it may hold secrets or is not source code"
    return None


def resolve(root: str, relative: str, realpath: Callable[[str], str] = os.path.realpath) -> str:
    """The real path of `relative` inside `root`, or Refused. A link that leads out of the folder is refused."""
    pure = _plain(relative)
    problem = _denied(pure.parts)
    if problem:
        raise Refused(problem)
    base = realpath(root)
    target = realpath(os.path.join(base, *pure.parts)) if pure.parts else base
    if target != base and not target.startswith(base.rstrip(os.sep) + os.sep):
        raise Refused("that path leads outside the project folder")
    return target


def choose_root(roots: list[str], project: str | None) -> str:
    """The folder to read in: the one named (by its folder name), or the only one."""
    if not roots:
        raise Refused("this collector knows no project folder (start it with Docker Compose, or set APP_PATHS)")
    by_name = {os.path.basename(r.rstrip(os.sep)): r for r in roots}
    if project:
        if project in by_name:
            return by_name[project]
        raise Refused(f"there is no project folder named {project}. Known: {', '.join(sorted(by_name))}")
    if len(roots) == 1:
        return roots[0]
    raise Refused(f"several project folders exist ({', '.join(sorted(by_name))}): say which one")


def _looks_binary(sample: bytes) -> bool:
    return b"\x00" in sample


def read_file(root: str, relative: str, start: int = 1) -> dict[str, Any]:
    path = resolve(root, relative)
    if not os.path.isfile(path):
        raise Refused("there is no such file")
    if LOCKISH.search(path):
        raise Refused("lock files are long and not worth reading; ask for the package list instead")
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise Refused("that file is too big to read (over 200 KB)")
    with open(path, "rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if _looks_binary(raw[:2000]):
        raise Refused("that is not a text file")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    start = max(1, min(int(start), max(1, len(lines))))
    chunk = lines[start - 1:start - 1 + MAX_READ_LINES]
    numbered = "\n".join(f"{start + i:>5}  {safe_line(l)[:MAX_LINE_CHARS]}" for i, l in enumerate(chunk))
    more = len(lines) > start - 1 + len(chunk)
    return {"text": numbered[:MAX_REPLY_CHARS], "lines": len(lines), "from_line": start, "more": more}


def list_dir(root: str, relative: str = "") -> dict[str, Any]:
    path = resolve(root, relative)
    if not os.path.isdir(path):
        raise Refused("there is no such folder")
    entries = []
    for name in sorted(os.listdir(path)):
        if _denied((name,)) or name in SKIP_DIRS or name.startswith("."):
            continue
        full = os.path.join(path, name)
        entries.append(name + "/" if os.path.isdir(full) else name)
    return {"entries": entries[:MAX_LIST], "truncated": len(entries) > MAX_LIST}


def search(root: str, query: str, relative: str = "") -> dict[str, Any]:
    """Lines containing the text (a plain text search, case-insensitive; never a pattern), in text files under the folder."""
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= MAX_QUERY or "\x00" in query:
        raise Refused(f"the search text must be 2 to {MAX_QUERY} characters")
    needle = query.strip().lower()
    base = resolve(root, relative)
    if not os.path.isdir(base):
        raise Refused("there is no such folder")
    matches: list[str] = []
    scanned = 0
    for folder, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") and not DENIED_NAME.match(d))
        for name in sorted(files):
            if _denied((name,)) or LOCKISH.search(name):
                continue
            scanned += 1
            if scanned > MAX_SEARCH_FILES or len(matches) >= MAX_MATCHES:
                return {"matches": matches, "truncated": True}
            path = os.path.join(folder, name)
            try:
                if os.path.islink(path) or os.path.getsize(path) > MAX_FILE_BYTES:
                    continue
                with open(path, "rb") as handle:
                    raw = handle.read(MAX_FILE_BYTES)
            except OSError:
                continue
            if _looks_binary(raw[:2000]):
                continue
            shown = os.path.relpath(path, os.path.realpath(root)).replace(os.sep, "/")
            for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                if needle in line.lower():
                    matches.append(f"{shown}:{number}: {safe_line(' '.join(line.split()))[:200]}")
                    if len(matches) >= MAX_MATCHES:
                        break
    return {"matches": matches, "truncated": False}


def answer(request: dict[str, Any], roots: list[str]) -> dict[str, Any]:
    """The reply to one request: {"ok": True, ...} or {"ok": False, "error": "..."}. Never raises."""
    try:
        action = request.get("action")
        root = choose_root(roots, request.get("project") or None)
        path = request.get("path") or ""
        if action == "list":
            return {"ok": True, **list_dir(root, path)}
        if action == "read":
            return {"ok": True, **read_file(root, path, request.get("start") or 1)}
        if action == "search":
            return {"ok": True, **search(root, request.get("query") or "", path)}
        raise Refused("unknown request")
    except Refused as exc:
        return {"ok": False, "error": str(exc)}
    except (OSError, ValueError, TypeError) as exc:
        log.info("a code read failed (%s)", type(exc).__name__)
        return {"ok": False, "error": "that could not be read"}
