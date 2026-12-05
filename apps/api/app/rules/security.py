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

    # ---- someone probing, attacking or guessing logins
    probes = [r for r in recent if SENSITIVE_PATH.search(_path(r))]
    attacks = [r for r in recent if ATTACK_STRING.search(str(r.get("path") or "") + " " + str(r.get("message") or ""))]
    logins = [r for r in recent if r.get("http_status") in (401, 403)]
    if attacks or len(probes) >= PROBE_HITS or len(logins) >= LOGIN_FAILURES:
        if attacks:
            title = f"Attack strings were sent to the site ({len(attacks)} request{'s' if len(attacks) != 1 else ''}, for example SQL or script injection)"
            shown = [_path(r) or str(r.get("message")) for r in attacks]
        elif len(probes) >= PROBE_HITS:
            title = f"Someone is probing the site for weak pages ({len(probes)} requests in 15 minutes)"
            shown = [_path(r) for r in probes]
        else:
            title = f"Many failed logins or blocked requests ({len(logins)} in 15 minutes)"
            shown = [_path(r) for r in logins]
        out.firing[PROBE_TYPE] = Finding(
            type=PROBE_TYPE,
            severity="critical" if attacks else "warning",
            title=title,
            evidence={
                "probe_requests": len(probes), "attack_requests": len(attacks), "failed_logins": len(logins),
                "examples": [_example(p) for p in dict.fromkeys(shown) if p][:MAX_EXAMPLES],
                "window_minutes": int(WINDOW.total_seconds() // 60),
            },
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
