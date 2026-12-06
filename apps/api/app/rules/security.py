"""Security signs in the logs, found by plain rules (no model): someone probing for weak pages, attack strings, many failed logins,
and serious messages from the server itself (out of memory, disk full, a crash, a certificate error...).

It reads only the error lines the collectors already stored (cleaned of secrets), from the last few minutes. Nothing here changes
anything; it opens an incident, which shows on the dashboard and sends the usual WhatsApp alert, and closes it again after a quiet
window. Paths are shown without their query string.
"""

import re
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from app.redact import sanitize_log_line
from app.rules.engine import Evaluation, Finding

WINDOW = timedelta(minutes=15)
PROBE_TYPE = "security_probe"
LOG_ALERT_TYPE = "log_alert"
PROBE_HITS = 5        # requests for pages that only an attacker asks for
LOGIN_FAILURES = 20   # 401 or 403 answers in the window
MAX_EXAMPLES = 3
MAX_EXAMPLE_LENGTH = 160
APP_ERRORS_TYPE = "app_errors"
ERROR_LEVELS = {"error", "err", "crit", "critical", "alert", "emerg", "fatal", "panic", "warning", "warn"}
MAX_ERROR_EXAMPLES = 5
_NUMBERS = re.compile(r"\d+")

# Pages that no normal visitor asks for: configuration files, admin panels of software the site may not even run, system files.
SENSITIVE_PATH = re.compile(
    r"(?:^|/)(?:\.env|\.git|\.svn|\.aws|\.ssh|\.htpasswd|wp-login\.php|wp-admin|xmlrpc\.php|phpmyadmin|pma|adminer|"
    r"vendor/phpunit|actuator|server-status|cgi-bin|boaform|HNAP1|owa/auth)\b|/etc/passwd|\.\./|\.(?:bak|sql|old|swp)$",
    re.IGNORECASE,
)
# Strings that are only there to attack: SQL injection, script injection, Log4Shell, shell commands.
ATTACK_STRING = re.compile(r"union(?:\s|%20|\+)+select|'(?:\s|%20)*or(?:\s|%20)*'?1'?='?1|<script|%3cscript|\$\{jndi:|;(?:\s|%20)*(?:cat|wget|curl|sh|bash)\b|\bexec(?:\s|%20)*\(", re.IGNORECASE)
LEGACY_KIND = (
    ("sql_injection", re.compile(r"union(?:\s|%20|\+)+select|'(?:\s|%20)*or|%27(?:\s|%20)*or", re.IGNORECASE)),
    ("xss", re.compile(r"<script|%3cscript", re.IGNORECASE)),
    ("command_injection", re.compile(r"\$\{jndi:|;(?:\s|%20)*(?:cat|wget|curl|sh|bash)\b|\bexec(?:\s|%20)*\(", re.IGNORECASE)),
)
# A newer collector checks every request (decoded, whatever the answer) and tags the line "[attack: <kind>]".
_TAG = re.compile(r"\[attack: ([a-z_]+)\]")
_TIMES = re.compile(r"\(x(\d+)\)\s*$")
# What each kind is called on the dashboard and in the alert.
KIND_NAMES = {
    "sql_injection": "SQL injection", "xss": "cross-site scripting (XSS)", "path_traversal": "path traversal",
    "command_injection": "command injection", "sensitive_file": "probing for secret files", "scanner": "a vulnerability scanner",
    "brute_force": "password guessing (brute force)", "probe": "probing for weak pages", "failed_logins": "many failed logins",
}
# Kinds that are dangerous at once (critical); the others are a warning.
SERIOUS_KINDS = {"sql_injection", "xss", "path_traversal", "command_injection", "brute_force"}

# Serious messages a server or an app writes about itself, with a plain name for each.
SERIOUS = (
    ("the server ran out of memory", re.compile(r"out of memory|oom[- ]?kill|killed process \d+", re.IGNORECASE)),
    ("the disk is full", re.compile(r"no space left on device|disk (?:is )?full", re.IGNORECASE)),
    ("too many open files", re.compile(r"too many open files", re.IGNORECASE)),
    ("a program crashed", re.compile(r"segmentation fault|segfault|\bpanic:|fatal error|core dumped", re.IGNORECASE)),
    ("failed logins on the server", re.compile(r"authentication fail|failed password|invalid user", re.IGNORECASE)),
    ("a certificate problem", re.compile(r"certificate (?:verify failed|has expired|is not valid)|ssl[_ ]?(?:handshake|error)|tls handshake error", re.IGNORECASE)),
    ("the database cannot be reached", re.compile(r"could not connect to (?:server|database)|database (?:is )?(?:down|unavailable)|deadlock detected|too many connections", re.IGNORECASE)),
)


def _path(row: dict[str, Any]) -> str:
    return str(row.get("path") or "").split("?", 1)[0]


def _example(text: str) -> str:
    return sanitize_log_line(text, MAX_EXAMPLE_LENGTH)


MAX_ATTACK_EXAMPLES = 8  # one per kind first, so every attack seen has an example


def _rank(kinds: dict[str, int]) -> list[str]:
    """The dangerous kinds first, then the busiest."""
    return sorted(kinds, key=lambda k: (k not in SERIOUS_KINDS, -kinds[k]))


def _probe_finding(kinds: dict[str, int], examples: list[str], probes: int, attacks: int, logins: int) -> Finding:
    """The incident for the attacks seen: every kind named with its count, critical when any is dangerous."""
    ranked = _rank(kinds)
    named = ", ".join(f"{KIND_NAMES.get(k, k)} ({kinds[k]})" for k in ranked)
    if attacks:
        title = f"Attack strings were sent to the site: {named}"
    elif "brute_force" in ranked or ranked == ["failed_logins"]:
        title = f"Many failed logins or password guessing: {named}"
    elif ranked == ["scanner"]:
        title = f"A vulnerability scanner is testing the site ({kinds['scanner']} requests)"
    else:
        title = f"Someone is probing the site for weak pages: {named}"
    return Finding(
        type=PROBE_TYPE,
        severity="critical" if any(k in SERIOUS_KINDS for k in ranked) else "warning",
        title=title,
        evidence={
            "probe_requests": probes, "attack_requests": attacks, "failed_logins": logins,
            "kinds": {k: kinds[k] for k in ranked}, "examples": examples,
            "window_minutes": int(WINDOW.total_seconds() // 60),
        },
    )


def merge_probe(old_evidence: Any, finding: Finding) -> tuple[Finding, list[str]]:
    """An open attack incident and what the newest check found, as one: every kind seen while it is open (the highest count in any
    15-minute window), examples of each, and the title and severity worked out again. Also returns the kinds that are new."""
    old = old_evidence if isinstance(old_evidence, dict) else {}
    old_kinds = {k: v for k, v in (old.get("kinds") or {}).items() if isinstance(k, str) and isinstance(v, int)} if isinstance(old.get("kinds"), dict) else {}
    new_kinds = finding.evidence.get("kinds") or {}
    kinds = {k: max(old_kinds.get(k, 0), new_kinds.get(k, 0)) for k in {**old_kinds, **new_kinds}}
    old_examples = [e for e in old.get("examples") or [] if isinstance(e, str)]
    examples = list(dict.fromkeys(list(finding.evidence.get("examples") or []) + old_examples))[:MAX_ATTACK_EXAMPLES]
    def most(key: str) -> int:
        value = old.get(key)
        return max(value if isinstance(value, int) else 0, int(finding.evidence.get(key) or 0))
    merged = _probe_finding(kinds, examples, most("probe_requests"), most("attack_requests"), most("failed_logins"))
    return merged, [k for k in _rank(kinds) if k not in old_kinds]


def _times(row: dict[str, Any]) -> int:
    """How many requests a line stands for: the collector sends a line repeated in one cycle once, ending in "(x37)"."""
    m = _TIMES.search(str(row.get("message") or ""))
    return int(m[1]) if m else 1


def _kind(row: dict[str, Any]) -> str | None:
    """The kind of attack a line is: the collector's tag, else the older patterns on the path and the message."""
    message = str(row.get("message") or "")
    if m := _TAG.search(message):
        return m[1]
    text = str(row.get("path") or "") + " " + message
    for kind, pattern in LEGACY_KIND:
        if pattern.search(text):
            return kind
    return "sql_injection" if ATTACK_STRING.search(text) else None


def _shown(row: dict[str, Any]) -> str:
    """An example for the incident: the path and what matched for a tagged line, else the path without its query."""
    message = str(row.get("message") or "")
    if m := _TAG.search(message):
        after = _TIMES.sub("", message[m.end():]).strip()
        return f"{_path(row) or message[: m.start()].strip()} {after}".strip()
    return _path(row) or message


def evaluate_security(rows: Sequence[dict[str, Any]], now: datetime | None = None) -> Evaluation:
    """Findings from the stored error lines of ONE site. `rows` are error_logs rows (any age; only the last window counts)."""
    now = now or datetime.now(timezone.utc)
    recent = []
    for row in rows:
        try:
            when = datetime.fromisoformat(str(row["occurred_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if now - when <= WINDOW:
            recent.append(row)

    out = Evaluation()

    # ---- someone probing, attacking or guessing logins. Each line counts for the requests it stands for ("(x37)").
    counts: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    probes = attacks = logins = 0
    for r in recent:
        kind, n = _kind(r), _times(r)
        if kind is None and SENSITIVE_PATH.search(_path(r)):
            kind = "probe"
        if kind is None and r.get("http_status") in (401, 403):
            kind = "failed_logins"
        if kind is None:
            continue
        counts[kind] += n
        examples.setdefault(kind, []).append(_shown(r))
        if kind in ("probe", "sensitive_file"):
            probes += n
        elif kind in ("failed_logins", "brute_force"):
            logins += n
        elif kind != "scanner":
            attacks += n
    firing = [
        k for k in counts
        # An injection is serious from the first request; brute force and scanners are tagged only past the collector's own limit.
        if k in SERIOUS_KINDS or k == "scanner"
        or (k in ("probe", "sensitive_file") and probes >= PROBE_HITS)
        or (k == "failed_logins" and logins >= LOGIN_FAILURES)
    ]
    if firing:
        # One example of every kind first, so each attack shows, then more of the busiest.
        firsts = [examples[k][0] for k in _rank({k: counts[k] for k in firing})]
        rest = [e for k in _rank({k: counts[k] for k in firing}) for e in examples[k][1:]]
        out.firing[PROBE_TYPE] = _probe_finding(
            {k: counts[k] for k in firing},
            [_example(e) for e in dict.fromkeys(firsts + rest) if e][:MAX_ATTACK_EXAMPLES],
            probes, attacks, logins,
        )
    else:
        out.clear.add(PROBE_TYPE)

    # ---- serious messages from the server itself
    found: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for row in recent:
        message = str(row.get("message") or "")
        for name, pattern in SERIOUS:
            if pattern.search(message):
                found[name] += 1
                examples.setdefault(name, _example(message))
    if found:
        name, count = found.most_common(1)[0]
        out.firing[LOG_ALERT_TYPE] = Finding(
            type=LOG_ALERT_TYPE,
            severity="critical" if name in ("the server ran out of memory", "the disk is full") else "warning",
            title=f"The logs say {name} ({count} line{'s' if count != 1 else ''} in 15 minutes)",
            evidence={"kinds": dict(found), "examples": [examples[n] for n, _ in found.most_common(MAX_EXAMPLES)], "window_minutes": int(WINDOW.total_seconds() // 60)},
        )
    else:
        out.clear.add(LOG_ALERT_TYPE)

    # ---- any error or warning the app or the server wrote (a visitor's 4xx is not the site's error)
    errors: Counter[str] = Counter()
    first_line: dict[str, str] = {}
    for row in recent:
        status = row.get("http_status")
        level = str(row.get("level") or "").lower()
        if isinstance(status, int) and status < 500:
            continue  # a request that answered (or a visitor's 4xx) is not an error of the site
        # The collector only sends error and warning lines, so a line with no level is one of them; info and debug are skipped.
        if level and level not in ERROR_LEVELS and not (isinstance(status, int) and status >= 500):
            continue
        text = _example(str(row.get("message") or _path(row) or ""))
        if not text:
            continue
        key = _NUMBERS.sub("#", text)[:80]  # the same error with another id or time is one kind
        errors[key] += 1
        first_line.setdefault(key, f"{level or (f'HTTP {status}' if status else 'error')}: {text}")
    if errors:
        total = sum(errors.values())
        has_error = any(not v.lower().startswith(("warn", "notice")) for v in first_line.values())
        out.firing[APP_ERRORS_TYPE] = Finding(
            type=APP_ERRORS_TYPE,
            severity="warning",
            title=f"New {'errors' if has_error else 'warnings'} in the logs: {total} line{'s' if total != 1 else ''} of {len(errors)} kind{'s' if len(errors) != 1 else ''} in 15 minutes",
            evidence={
                "lines": total, "kinds": len(errors),
                "examples": [f"{first_line[k]} (x{n})" if n > 1 else first_line[k] for k, n in errors.most_common(MAX_ERROR_EXAMPLES)],
                "window_minutes": int(WINDOW.total_seconds() // 60),
            },
        )
    else:
        out.clear.add(APP_ERRORS_TYPE)
    return out
