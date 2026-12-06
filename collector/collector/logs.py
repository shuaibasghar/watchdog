"""Reads the error lines of the web server and of the monitored containers, cleans them and hands them to the sender.

Where the lines come from (each one is optional and set in the .env):
- Caddy's JSON log file (`CADDY_LOG_PATH`): requests that got a 4xx or 5xx, and Caddy's own errors.
- Nginx's access log (`NGINX_ACCESS_LOG`, the default "combined" format) and error log (`NGINX_ERROR_LOG`).
- The output of the containers the owner marked for monitoring (`watchdog.monitor=true`), only the lines that look like errors.

What is sent, and what is not:
- Only failures: no successful request is ever sent. A 5xx is always kept, a 4xx is capped (scanners make thousands).
- A request line becomes "GET /checkout returned 500": the method, the path WITHOUT its query string (that is where tokens
  and personal data end up), and the status. The client address, the user agent and the referrer are never read into a line.
- Every line goes through `clean_line` (secrets, emails and IP addresses replaced, one line, capped) before it leaves.
- The same line repeated in one cycle is sent once with "(x37)".
- At most MAX_LINES_PER_CYCLE lines per cycle. A flood is summarised, not forwarded.

A log file that is missing, unreadable or in a format nobody expected never stops a cycle: it is reported once in the
collector's own log and skipped. On the first read a file is read from its END, so history is not replayed.
"""

import json
import logging
import os
import re
from collections import Counter, deque
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote_plus, urlsplit

from collector.actions import ActionFailed, ContainerRuntime
from collector.redact import clean_line

log = logging.getLogger(__name__)

MAX_LINES_PER_CYCLE = 50
MAX_4XX_PER_CYCLE = 10
MAX_BYTES_PER_READ = 256 * 1024  # a flood is cut here: the newest part of it is read
MAX_RAW_LINE = 4000  # a longer line is cut before parsing
MAX_LINES_PER_READ = 5000  # of the journal, per cycle
CONTAINER_TAIL = 200  # lines asked of Docker per container per cycle
WEB_CONTAINER_TAIL = 6000  # a web server container writes a line per request, so it is read more deeply to count them
MAX_MESSAGE = 300
MAX_PATH = 200
MAX_COUNTED_PATHS = 500  # distinct paths remembered per cycle; a scan with random paths cannot grow memory


@dataclass(frozen=True)
class LogLine:
    """One cleaned line, in the shape the API expects (see `LogLineIn` in apps/api/app/schemas.py)."""

    occurred_at: str
    source: str  # caddy, nginx or docker
    message: str
    level: str | None = None
    http_status: int | None = None
    method: str | None = None
    path: str | None = None
    container_name: str | None = None

    def priority(self) -> int:
        """Higher is kept first when a cycle has too many lines."""
        if self.http_status and self.http_status >= 500:
            return 3
        if "[attack: " in self.message:
            return 2  # an attack is kept before ordinary 4xx, whatever the site answered
        if self.level in ("critical", "error"):
            return 2
        return 1 if self.http_status else 0


def _path_only(uri: str) -> str:
    """The path of a request target, with no query string and no fragment."""
    return clean_line(urlsplit(uri).path or uri.split("?", 1)[0], MAX_PATH)


# ---- requests that are attacks, whatever the site answered
#
# An attack that the site answers with 200 (a search page that shows `<script>` back, a login form that says "wrong password" with a 200)
# never shows up among the failures, and the attack itself sits in the query string, which is not sent. So every request line of the
# access log is also checked here: the target decoded (twice, for double encoding) against the patterns below, and the user agent against
# the names of known scanners. A request that matches is sent as ONE line tagged "[attack: <kind>]" with the path and only the part of
# the query that matched (cleaned like every line), never the rest of the query, the client address or the user agent itself.

ATTACK_TAG = "[attack: {}]"
ATTACK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sql_injection", re.compile(
        r"union(?:\s+all)?\s+select|'\s*(?:or|and)\s+'?\w*'?\s*(?:=|like)\s*'?\w*|\b(?:or|and)\s+\d+\s*=\s*\d+|\bsleep\s*\(\s*\d|benchmark\s*\(|"
        r"waitfor\s+delay|;\s*(?:drop|delete|insert|update|truncate)\s|information_schema|pg_sleep|'\s*(?:--|#)|admin'\s*--", re.IGNORECASE)),
    ("xss", re.compile(
        r"<\s*/?\s*script|<\s*(?:svg|img|iframe|body|details|video|audio|input)\b[^>]*\bon\w+\s*=|\bon(?:error|load|mouseover|focus|click|toggle)\s*=|"
        r"javascript\s*:|document\.(?:cookie|domain|location)|<\s*iframe|\balert\s*\(|\bprompt\s*\(|\beval\s*\(", re.IGNORECASE)),
    ("command_injection", re.compile(
        r"(?:[;|`]|\$\(|&&)\s*(?:cat|wget|curl|sh|bash|nc|ncat|id|whoami|uname|ping|nslookup|powershell|python|perl)\b|\$\{jndi:", re.IGNORECASE)),
    ("path_traversal", re.compile(r"(?:\.\.[/\\]){1,}|/etc/(?:passwd|shadow|hosts)|\bwin\.ini\b|\bboot\.ini\b|/proc/self/|c:\\windows", re.IGNORECASE)),
    ("sensitive_file", re.compile(
        r"(?:^|/)(?:\.env|\.git|\.svn|\.aws|\.ssh|\.htpasswd|\.ds_store|wp-config\.php|wp-login\.php|xmlrpc\.php|phpmyadmin|adminer(?:\.php)?|"
        r"vendor/phpunit|server-status|cgi-bin|boaform|HNAP1|owa/auth|actuator/(?:env|heapdump))\b|\.(?:bak|sql|old|swp)$", re.IGNORECASE)),
)
# Tools that say who they are in the user agent.
SCANNER_AGENT = re.compile(
    r"(?i)\b(sqlmap|nikto|nuclei|nmap|masscan|zgrab|gobuster|dirbuster|dirb|ffuf|wfuzz|feroxbuster|wpscan|acunetix|nessus|openvas|"
    r"burp|owasp[ _-]?zap|hydra|medusa|whatweb|jaeles|arachni|commix|xsstrike|dalfox|netsparker|qualys|skipfish|w3af|joomscan)\b"
)
MAX_SNIPPET = 120
# Pages where people sign in: many POSTs to one of these in a cycle is someone guessing passwords.
LOGIN_PATH = re.compile(r"(?i)(?:^|/)(?:login|log-in|signin|sign-in|sign_in|auth(?:enticate)?|session|wp-login\.php|user/login|account/login|token)(?:/|$|\.)")
BRUTE_FORCE_PER_CYCLE = 15  # sign-in attempts on one page in one cycle (30 s): a person types far fewer
SCAN_MISSING_PATHS = 25  # different missing pages (4xx) asked for in one cycle: a tool walking a word list

_NGINX_FULL = re.compile(
    r'^\S+ \S+ \S+ \[(?P<time>[^\]]+)\] "(?P<method>[A-Z]{3,10}) (?P<target>\S+)[^"]*" (?P<status>\d{3}) \S+(?: "(?:[^"\\]|\\.)*" "(?P<agent>(?:[^"\\]|\\.)*)")?'
)
_HEX_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")


def _decoded(text: str) -> str:
    """The text as the application sees it: nginx's \\xNN escapes and URL encoding undone (twice, for double encoding)."""
    text = _HEX_ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)
    for _ in range(2):
        text = unquote_plus(text)
    return text


def find_attack(target: str, agent: str = "") -> tuple[str, str] | None:
    """(kind, what matched) for a request that is an attack, else None. `target` is the path with its query, as logged."""
    split = urlsplit(target)
    path = _decoded(split.path or target.split("?", 1)[0])
    pairs = [(_decoded(k), _decoded(v)) for k, _, v in (p.partition("=") for p in split.query.split("&") if p)] if split.query else []
    for kind, pattern in ATTACK_PATTERNS:
        if pattern.search(path):
            return kind, ""
        for name, value in pairs:
            if pattern.search(value) or pattern.search(name):
                return kind, f"{name}={value}" if value else name
    if agent and (m := SCANNER_AGENT.search(_decoded(agent))):
        return "scanner", m[1].lower()
    return None


def attack_line(raw: str, source: str) -> LogLine | None:
    """A request line of the access log (any status) that is an attack, as a tagged line; None for anything else."""
    if source == "caddy":
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
        request = data.get("request") if isinstance(data, dict) else None
        if not isinstance(request, dict) or not isinstance(request.get("uri"), str):
            return None
        headers = request.get("headers") if isinstance(request.get("headers"), dict) else {}
        agents = headers.get("User-Agent") or headers.get("user-agent") or []
        agent = agents[0] if isinstance(agents, list) and agents and isinstance(agents[0], str) else ""
        method, target = str(request.get("method") or "GET")[:10].upper(), request["uri"]
        status = data.get("status") if isinstance(data.get("status"), int) else None
        ts = data.get("ts")
        when = datetime.fromtimestamp(ts, timezone.utc) if isinstance(ts, (int, float)) else datetime.now(timezone.utc)
    elif source == "nginx":
        m = _NGINX_FULL.match(raw)
        if not m:
            return None
        method, target, status, agent = m["method"], m["target"], int(m["status"]), m["agent"] or ""
        try:
            when = datetime.strptime(m["time"], "%d/%b/%Y:%H:%M:%S %z").astimezone(timezone.utc)
        except ValueError:
            when = datetime.now(timezone.utc)
    else:
        return None
    found = find_attack(target, agent)
    if found is None:
        return None
    kind, matched = found
    path = _path_only(target)
    what = ""
    if matched:
        what = f" (tool: {matched})" if kind == "scanner" else f" {clean_line(matched, MAX_SNIPPET)}"
    status_text = f" returned {status}" if status else ""
    return LogLine(
        occurred_at=when.isoformat(), source=source, message=clean_line(f"{method} {path}{status_text} {ATTACK_TAG.format(kind)}{what}", MAX_MESSAGE),
        level="warning", http_status=status if status and 100 <= status <= 599 else None, method=method, path=path,
    )


def is_attack(line: "LogLine") -> bool:
    return "[attack: " in line.message


def _level_for_status(status: int) -> str:
    return "error" if status >= 500 else "warning"


# ---- parsers: each returns a LogLine, or None when the line is not an error or not in that format

def _caddy_level(level: str, status: int | None) -> str | None:
    if level in ("fatal", "panic", "critical"):
        return "critical"
    if level in ("error", "warn"):
        return "error" if level == "error" else "warning"
    return _level_for_status(status) if status else None


def parse_caddy(raw: str) -> LogLine | None:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    request = data.get("request") if isinstance(data.get("request"), dict) else {}
    status = data.get("status") if isinstance(data.get("status"), int) else None
    level = str(data.get("level") or "").lower()
    ts = data.get("ts")
    when = datetime.fromtimestamp(ts, timezone.utc) if isinstance(ts, (int, float)) else datetime.now(timezone.utc)
    failed = (status is not None and status >= 400) or level in ("error", "fatal", "panic", "critical")
    if not failed:
        return None
    method = str(request.get("method") or "")[:10].upper() or None
    path = _path_only(str(request.get("uri") or "")) if request.get("uri") else None
    what = str(data.get("error") or data.get("err") or "").strip()
    if status is not None and method and path:
        message = f"{method} {path} returned {status}" + (f": {what}" if what else "")
    else:
        message = str(data.get("msg") or "") + (f": {what}" if what else "")
    if not message.strip():
        return None
    return LogLine(
        occurred_at=when.isoformat(), source="caddy", message=clean_line(message, MAX_MESSAGE),
        level=_caddy_level(level, status),
        http_status=status if status and 100 <= status <= 599 else None, method=method, path=path,
    )


_NGINX_ACCESS = re.compile(
    r'^\S+ \S+ \S+ \[(?P<time>[^\]]+)\] "(?P<method>[A-Z]{3,10}) (?P<target>\S+)[^"]*" (?P<status>\d{3}) '
)


def parse_nginx_access(raw: str) -> LogLine | None:
    m = _NGINX_ACCESS.match(raw)
    if not m:
        return None
    status = int(m["status"])
    if status < 400:
        return None
    try:
        when = datetime.strptime(m["time"], "%d/%b/%Y:%H:%M:%S %z")
    except ValueError:
        when = datetime.now(timezone.utc)
    path = _path_only(m["target"])
    return LogLine(
        occurred_at=when.astimezone(timezone.utc).isoformat(), source="nginx", message=clean_line(f"{m['method']} {path} returned {status}", MAX_MESSAGE),
        level=_level_for_status(status), http_status=status, method=m["method"], path=path,
    )


_NGINX_ERROR = re.compile(r"^(?P<time>\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) \[(?P<level>\w+)\] \d+#\d+: (?:\*\d+ )?(?P<message>.*)$")
_NGINX_LEVELS = {"crit": "critical", "alert": "critical", "emerg": "critical", "error": "error"}
_NGINX_REQUEST = re.compile(r'request: "(?P<method>[A-Z]{3,10}) (?P<target>\S+)')


def parse_nginx_error(raw: str) -> LogLine | None:
    m = _NGINX_ERROR.match(raw)
    if not m or m["level"] not in _NGINX_LEVELS:
        return None
    try:
        # Nginx writes its error log in the server's local time, without a zone.
        when = datetime.strptime(m["time"], "%Y/%m/%d %H:%M:%S").astimezone(timezone.utc)
    except ValueError:
        when = datetime.now(timezone.utc)
    message = m["message"]
    request = _NGINX_REQUEST.search(message)
    # What matters is before ", client: ...": the address and the host header come after it.
    message = message.split(", client:", 1)[0]
    return LogLine(
        occurred_at=when.isoformat(), source="nginx", message=clean_line(message, MAX_MESSAGE), level=_NGINX_LEVELS[m["level"]],
        method=request["method"] if request else None, path=_path_only(request["target"]) if request else None,
    )


_ERRORISH = re.compile(r"(?i)\b(error|exception|traceback|fatal|panic|critical|segfault|out of memory|oom|killed|refused|unreachable|timed? ?out|failed)\b")
_CRITICAL = re.compile(r"(?i)\b(fatal|panic|critical|segfault|out of memory|oom)\b")
_WARNING_ONLY = re.compile(r"(?i)\b(warn|warning)\b")
_STAMP = re.compile(r"^(?P<ts>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))\s?(?P<rest>.*)$")


def parse_container_line(raw: str, name: str) -> LogLine | None:
    """A line of `docker logs --timestamps`: an RFC 3339 time, then the text. Only error looking text is kept."""
    m = _STAMP.match(raw)
    if m:
        text = m["rest"]
        ts = re.sub(r"(\.\d{1,6})\d*", r"\1", m["ts"]).replace("Z", "+00:00")
        try:
            when = datetime.fromisoformat(ts).astimezone(timezone.utc)
        except ValueError:
            when = datetime.now(timezone.utc)
    else:
        text, when = raw, datetime.now(timezone.utc)
    if not text.strip() or not _ERRORISH.search(text):
        return None
    level = "critical" if _CRITICAL.search(text) else ("error" if re.search(r"(?i)\b(error|exception|traceback|refused|failed|unreachable|timed? ?out)\b", text) else "warning")
    return LogLine(occurred_at=when.isoformat(), source="docker", message=clean_line(text, MAX_MESSAGE), level=level, container_name=name)


def request_info(raw: str, source: str) -> tuple[str, str, int | None] | None:
    """(method, path, status) of a request line of the access log (any status), or None for a line that is not a request.

    Only these three are read: no query string, address, user agent or referrer. Used to count traffic, so the successful
    requests that are never sent are still counted."""
    if source == "caddy":
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
        request = data.get("request") if isinstance(data, dict) else None
        uri = request.get("uri") if isinstance(request, dict) else None
        if not (isinstance(uri, str) and uri):
            return None
        status = data.get("status") if isinstance(data.get("status"), int) else None
        return str(request.get("method") or "GET")[:10].upper(), _path_only(uri), status if status and 100 <= status <= 599 else None
    m = _NGINX_ACCESS.match(raw)
    return (m["method"], _path_only(m["target"]), int(m["status"])) if m else None


def request_path(raw: str, source: str) -> str | None:
    """The path of a request line of the access log (any status), or None for a line that is not a request."""
    info = request_info(raw, source)
    return info[1] if info else None


# Paths an owner asks about by name, kept in the per-endpoint counts even when they are rare (a sign-up is never one of the busiest paths).
_INTERESTING = re.compile(r"(?i)sign[-_]?up|register|login|log[-_]?in|sign[-_]?in|auth|token|checkout|payment|order|contact|subscribe|webhook|admin|upload|password|reset|verify|logout|search")
MAX_ENDPOINTS = 10  # the busiest (method, path) pairs sent per cycle
MAX_INTERESTING = 10  # and as many more that match the words above


# ---- reading a file that grows

class JournalTail:
    """The access log of a Caddy that runs as a system service and writes to the system journal (its default, when its Caddyfile has a
    `log` block with no file). Same shape as `FileTail`: `read()` gives the lines written since the last call. Only the unit "caddy"
    is ever asked for, and the user running the collector needs read access to the journal (group systemd-journal)."""

    TIMEOUT_SEC = 10

    def __init__(self, unit: str = "caddy", run=None, clock=None):
        self.path = f"journal:{unit}"
        self._unit = unit
        self._run = run or self._journalctl
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._last: datetime | None = None

    def _journalctl(self, args: list[str]) -> str:
        import subprocess

        done = subprocess.run(["journalctl", *args], capture_output=True, text=True, timeout=self.TIMEOUT_SEC)
        if done.returncode != 0:
            raise OSError("journalctl failed")
        return done.stdout

    def read(self) -> list[str]:
        now = self._clock()
        since, self._last = self._last, now
        if since is None:
            return []  # the first read only starts the clock: what was written before the collector started is not sent
        out = self._run(["-u", self._unit, "-o", "cat", "--no-pager", "-q", "--since", f"@{int(since.timestamp())}"])
        return [line for line in out.splitlines()[:MAX_LINES_PER_READ] if line.strip()]


class FileTail:
    """The new complete lines of a log file since the last read. Follows rotation and truncation.

    The first read goes to the end of the file (nothing from before the collector started is sent). If a lot was written
    since the last read (a flood), only the newest MAX_BYTES_PER_READ are read.
    """

    def __init__(self, path: str, max_bytes: int = MAX_BYTES_PER_READ):
        self.path, self.max_bytes = path, max_bytes
        self._inode: int | None = None
        self._offset = 0
        self._started = False

    def read(self) -> list[str]:
        try:
            stat = os.stat(self.path)
        except FileNotFoundError:
            # The file may appear later (the web server has not logged yet) or be between two rotations.
            # A file that shows up after the collector started is read from its top: all of it is new.
            self._started, self._inode, self._offset = True, None, 0
            return []
        if not self._started:
            self._started, self._inode, self._offset = True, stat.st_ino, stat.st_size
            return []
        if stat.st_ino != self._inode or stat.st_size < self._offset:
            self._inode, self._offset = stat.st_ino, 0  # a new file: read it from the top
        start = self._offset
        if stat.st_size - start > self.max_bytes:
            start = stat.st_size - self.max_bytes
            skipped = True
        else:
            skipped = False
        with open(self.path, "rb") as f:
            f.seek(start)
            data = f.read(self.max_bytes)
        end = data.rfind(b"\n")
        if end < 0:
            # No complete line yet. A huge line without an end must not block the file for ever.
            self._offset = start + len(data) if len(data) >= self.max_bytes else start
            return []
        self._offset = start + end + 1
        lines = data[: end + 1].decode("utf-8", errors="replace").splitlines()
        if skipped and lines:
            lines = lines[1:]  # the first line was cut in the middle
        return [line[:MAX_RAW_LINE] for line in lines if line.strip()]


# ---- putting it together

def _collapse(lines: list[LogLine]) -> list[LogLine]:
    """The same line many times becomes one line with a count."""
    counts: Counter[tuple] = Counter()
    first: dict[tuple, LogLine] = {}
    for line in lines:
        key = (line.source, line.container_name, line.level, line.http_status, line.method, line.path, line.message)
        counts[key] += 1
        first.setdefault(key, line)
    out = []
    for key, line in first.items():
        n = counts[key]
        out.append(line if n == 1 else LogLine(**{**asdict(line), "message": f"{line.message} (x{n})"[: MAX_MESSAGE + 8]}))
    return out


def select(lines: list[LogLine], limit: int = MAX_LINES_PER_CYCLE) -> list[LogLine]:
    """Few 4xx, all the worst first, never more than `limit`; the result is in time order."""
    lines = _collapse(lines)
    kept, client_errors = [], 0
    for line in sorted(lines, key=lambda l: (-l.priority(), l.occurred_at)):
        if line.http_status and 400 <= line.http_status < 500 and line.level != "error" and not is_attack(line):
            client_errors += 1
            if client_errors > MAX_4XX_PER_CYCLE:
                continue
        kept.append(line)
    kept = kept[:limit]
    return sorted(kept, key=lambda l: l.occurred_at)


class LogReader:
    """Collects the error lines of one cycle. Built once; keeps what it needs between cycles."""

    def __init__(
        self, *, caddy: str = "", nginx_access: str = "", nginx_error: str = "",
        containers: ContainerRuntime | None = None, docker: bool = True, clock=lambda: datetime.now(timezone.utc), caddy_journal: bool = False,
    ):
        # A Caddy that logs to the system journal has no file: it is read with journalctl, only when asked for and no file is given.
        self._caddy = FileTail(caddy) if caddy else (JournalTail("caddy") if caddy_journal else None)
        self._nginx_access = FileTail(nginx_access) if nginx_access else None
        self._nginx_error = FileTail(nginx_error) if nginx_error else None
        self._containers = containers if docker else None
        self._clock = clock
        self._since: datetime | None = None
        self._recent: deque[tuple] = deque(maxlen=1000)  # container lines already sent, for the one second of overlap
        self._warned: set[str] = set()
        self._web: dict[str, str | None] = {}  # container name -> "nginx", "caddy" or None, found once from its image or its name
        self._last_read: datetime | None = None
        self.traffic: dict | None = None  # of the last read(): requests, seconds, top_path, top_path_requests, endpoints
        self._endpoints: Counter[tuple] = Counter()  # of this cycle: (method, path, status class) -> requests

    @property
    def enabled(self) -> bool:
        return any((self._caddy, self._nginx_access, self._nginx_error, self._containers))

    def _warn_once(self, key: str, message: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(message)

    def _files(self) -> tuple[list[LogLine], Counter | None]:
        """The error lines of the files, and how often each path was requested (None when no access log is set)."""
        found: list[LogLine] = []
        counted: Counter | None = None
        sources = (
            (self._caddy, parse_caddy, "caddy"), (self._nginx_access, parse_nginx_access, "nginx"), (self._nginx_error, parse_nginx_error, ""),
        )
        for tail, parse, source in sources:
            if tail is None:
                continue
            # Both Caddy and Nginx in front of each other would count one visit twice: the first access log wins.
            count_here = bool(source) and counted is None
            paths: Counter = Counter()
            try:
                for raw in tail.read():
                    if count_here and (info := request_info(raw, source)) is not None:
                        path = info[1]
                        if path in paths or len(paths) < MAX_COUNTED_PATHS:
                            paths[path] += 1
                            self._note_endpoint(info)
                        else:
                            paths[""] += 1  # counted in the total, never the top
                    if (line := (attack_line(raw, source) if source else None) or parse(raw)) is not None:
                        found.append(line)
            except OSError as exc:
                self._warn_once(tail.path, f"cannot read the log file {tail.path}: {type(exc).__name__}")
            if count_here:
                counted = paths
        return found, counted

    def _patterns(self, now: datetime) -> list[LogLine]:
        """Attacks that no single request shows, from this cycle's counts: many sign-in attempts on one page (guessing passwords), and
        many different missing pages (a scanner walking a word list). One summary line each, tagged like the other attacks."""
        out: list[LogLine] = []
        tries: Counter[str] = Counter()
        refused: Counter[str] = Counter()
        missing: set[str] = set()
        for (method, path, klass), n in self._endpoints.items():
            if method == "POST" and LOGIN_PATH.search(path):
                tries[path] += n
                if klass == 4:
                    refused[path] += n
            if klass == 4:
                missing.add(path)
        at = now.isoformat()
        for path, n in tries.most_common(3):
            if n >= BRUTE_FORCE_PER_CYCLE:
                out.append(LogLine(
                    occurred_at=at, source="watchdog", level="warning", method="POST", path=path,
                    message=clean_line(f"POST {path}: {n} sign-in attempts in one check, {refused[path]} refused {ATTACK_TAG.format('brute_force')}", MAX_MESSAGE),
                ))
        if len(missing) >= SCAN_MISSING_PATHS:
            examples = ", ".join(sorted(missing)[:3])
            out.append(LogLine(
                occurred_at=at, source="watchdog", level="warning",
                message=clean_line(f"{len(missing)} different missing pages asked for in one check, for example {examples} {ATTACK_TAG.format('scanner')}", MAX_MESSAGE),
            ))
        return out

    def _note_endpoint(self, info: tuple[str, str, int | None]) -> None:
        method, path, status = info
        key = (method, path, (status // 100) if status else 0)
        if key in self._endpoints or len(self._endpoints) < 2 * MAX_COUNTED_PATHS:
            self._endpoints[key] += 1

    def _endpoint_list(self) -> list[dict]:
        """The busiest (method, path) pairs of the cycle, and the ones with a telling word in the path, with how many answered 4xx and 5xx."""
        merged: dict[tuple, dict] = {}
        for (method, path, klass), n in self._endpoints.items():
            row = merged.setdefault((method, path), {"method": method, "path": path, "requests": 0, "client_errors": 0, "server_errors": 0, "ok": 0})
            row["requests"] += n
            if klass == 4:
                row["client_errors"] += n
            elif klass == 5:
                row["server_errors"] += n
            elif klass in (2, 3):
                row["ok"] += n
        ranked = sorted(merged.values(), key=lambda r: -r["requests"])
        top = ranked[:MAX_ENDPOINTS]
        extra = [r for r in ranked[MAX_ENDPOINTS:] if _INTERESTING.search(r["path"])][:MAX_INTERESTING]
        return top + extra

    def _traffic(self, counted: Counter | None, now: datetime) -> dict | None:
        """Requests per window, from the access log. None on the first cycle (the window is unknown) and without a log."""
        previous, self._last_read = self._last_read, now
        if counted is None or previous is None:
            return None
        seconds = max(1, round((now - previous).total_seconds()))
        total = sum(counted.values())
        named = [(n, p) for p, n in counted.most_common(2) if p]
        top_path, top_requests = (named[0][1], named[0][0]) if named else (None, 0)
        return {"requests": total, "seconds": seconds, "top_path": top_path, "top_path_requests": top_requests, "endpoints": self._endpoint_list()}

    def _web_kind(self, name: str) -> str | None:
        """"nginx" or "caddy" for a container that runs that web server (by its image, else by its name), else None. Looked at once."""
        if name not in self._web:
            kind = None
            try:
                info = self._containers.inspect(name) if self._containers is not None else None
                image = (getattr(info, "image", "") or "").lower()
            except Exception:  # noqa: BLE001 - not knowing the image only means the name is used
                image = ""
            for word in ("nginx", "caddy"):
                if word in image or word in name.lower():
                    kind = word
                    break
            self._web[name] = kind
        return self._web[name]

    def _from_containers(self, now: datetime, count_traffic: bool = False) -> tuple[list[LogLine], Counter | None]:
        """The error lines of the containers and, when `count_traffic` (no access log FILE was found), how often each path was requested,
        counted from the output of a web server container (its access log goes to its output, not to a file)."""
        if self._containers is None:
            return [], None
        # The first cycle starts from now: the history from before the collector started is not sent.
        since = self._since or now
        found: list[LogLine] = []
        counted: Counter | None = None
        try:
            names = self._containers.list_monitored()
        except Exception as exc:  # Docker not reachable: the services report says so as well
            self._warn_once("docker-list", f"cannot list the containers for their logs: {type(exc).__name__}")
            return [], None
        for name in names:
            web = self._web_kind(name)
            try:
                text = self._containers.logs(name, since, WEB_CONTAINER_TAIL if web else CONTAINER_TAIL)
            except (ActionFailed, OSError, AttributeError) as exc:
                self._warn_once(f"docker-{name}", f"cannot read the logs of {name}: {type(exc).__name__}")
                continue
            # Only the first web server counts the visits (Nginx behind Caddy would count each visit twice).
            count_here = bool(web) and count_traffic and counted is None
            paths: Counter = Counter()
            for raw in text.splitlines():
                raw = raw[:MAX_RAW_LINE]
                line = None
                if web:
                    bare = _STAMP.sub(lambda m: m["rest"], raw, count=1)
                    if count_here and (info := request_info(bare, web)) is not None:
                        path = info[1]
                        if path in paths or len(paths) < MAX_COUNTED_PATHS:
                            paths[path] += 1
                            self._note_endpoint(info)
                        else:
                            paths[""] += 1
                    line = attack_line(bare, web) or (parse_caddy(bare) if web == "caddy" else parse_nginx_access(bare)) or parse_nginx_error(bare)
                    if line is not None:
                        line = LogLine(**{**asdict(line), "container_name": name})
                if line is None:
                    line = parse_container_line(raw, name)
                if line is None:
                    continue
                key = (name, line.occurred_at, line.message)
                if key not in self._recent:
                    self._recent.append(key)
                    found.append(line)
            if count_here:
                counted = paths
        return found, counted

    def read(self) -> list[dict]:
        """The lines of this cycle, ready for the payload (an empty list when there is nothing)."""
        now = self._clock()
        # The access log FILE and the web server CONTAINER's output are counted apart, and the one that saw more requests is used:
        # a file on the host often gets a trickle (a health check) while the real site is answered by an nginx in a container,
        # and when both log the same requests, taking the larger never counts a visit twice.
        file_endpoints: Counter[tuple] = Counter()
        container_endpoints: Counter[tuple] = Counter()
        self._endpoints = file_endpoints
        file_lines, counted = self._files()
        self._endpoints = container_endpoints
        container_lines, container_counted = self._from_containers(now, count_traffic=True)
        file_total = sum(counted.values()) if counted else 0
        container_total = sum(container_counted.values()) if container_counted else 0
        if container_counted is not None and container_total > file_total:
            counted, self._endpoints = container_counted, container_endpoints
        else:
            self._endpoints = file_endpoints
        self.traffic = self._traffic(counted, now)
        lines = file_lines + container_lines + self._patterns(now)
        # One second of overlap, because Docker's `since` counts whole seconds; `_recent` drops the repeats.
        self._since = now - timedelta(seconds=1)
        return [asdict(l) for l in select(lines)]
