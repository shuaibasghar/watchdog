"""Hide secrets and personal data in a log line BEFORE it leaves this server (docs/CONTEXT.md rule 4).

The API redacts again with the same rules, so a pattern missed here is still caught there. This copy is kept in the
collector on purpose: the collector must not depend on the API's code. A test in the API checks that the two
rule sets give the same result.
"""

import re

SECRET = "[secret]"
MAX_LINE_LENGTH = 300

# Order matters: more specific patterns first, so "Bearer <token>" is one secret and not two.
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(set-cookie|cookie)\s*:\s*[^\r\n]+"), r"\1: " + SECRET),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + SECRET + "@"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 " + SECRET),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), SECRET),
    (re.compile(r"\b(?:wd|sk|pk|ghp|gho|ghs|xox[abprs])[-_][A-Za-z0-9_-]{12,}"), SECRET),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|authorization|auth|session(?:id)?)"
            r"(\"?\s*[=:]\s*\"?)[^\s\"'&,;]+"
        ),
        r"\1\2" + SECRET,
    ),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"), "[ip]"),
    (re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}(?![\w:])"), "[ip]"),
    (re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4}::(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4}(?![\w:])"), "[ip]"),
    (re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b"), SECRET),
]

# Control and invisible characters (they can hide text).
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def clean_line(text: str, max_length: int = MAX_LINE_LENGTH) -> str:
    """One log line made safe to send: no control characters, one line, secrets and personal data replaced, capped."""
    text = _CONTROL.sub("", text.replace("\r", " ").replace("\n", " ").replace("\t", " "))
    text = redact(" ".join(text.split()))
    if len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text
