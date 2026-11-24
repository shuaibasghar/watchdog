"""How many days the site's TLS certificate has left.

Asked of the site itself from the collector's machine (a plain TLS handshake to the host of SITE_URL), so the API never
connects to an address a user typed. Checked every few hours, not every cycle; the last answer is sent with every sample.

Only the expiry is read. A certificate that fails for another reason (self-signed, wrong name) says nothing about expiry,
so it gives None, not a number. An expired certificate is -1: the handshake refuses it, so its exact age is not known.
"""

import logging
import socket
import ssl
import time
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

CHECK_EVERY_SEC = 6 * 3600
RETRY_AFTER_FAILURE_SEC = 3600
CONNECT_TIMEOUT_SEC = 5.0
EXPIRED = -1
_EXPIRED_VERIFY_CODE = 10  # X509_V_ERR_CERT_HAS_EXPIRED


def _https_parts(url: str):
    """The parts of an https address, or None for anything else (including an address urlsplit refuses)."""
    try:
        parts = urlsplit(url)
        return parts if parts.scheme == "https" and parts.hostname else None
    except ValueError:
        return None


def days_left(url: str, timeout: float = CONNECT_TIMEOUT_SEC, now: datetime | None = None) -> int | None:
    """Whole days until the certificate of an https address expires, EXPIRED if it has, None if it cannot be told."""
    parts = _https_parts(url)
    if parts is None:
        return None
    try:
        port = parts.port or 443
        with socket.create_connection((parts.hostname, port), timeout=timeout) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname) as tls:
                cert = tls.getpeercert()
    except ssl.SSLCertVerificationError as exc:
        return EXPIRED if exc.verify_code == _EXPIRED_VERIFY_CODE else None
    except (OSError, ValueError):
        return None
    if not cert or "notAfter" not in cert:
        return None
    try:
        expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), timezone.utc)
    except (ValueError, OverflowError):
        return None
    left = (expires - (now or datetime.now(timezone.utc))).total_seconds() // 86400
    return max(EXPIRED, int(left)) if left >= 0 else EXPIRED


class CertWatcher:
    """Asks every CHECK_EVERY_SEC (sooner after a failure) and remembers the answer in between."""

    def __init__(self, url: str, check: Callable[[str], int | None] = days_left, clock: Callable[[], float] = time.monotonic):
        self._url, self._check, self._clock = url, check, clock
        self._next = 0.0
        self.value: int | None = None

    @property
    def enabled(self) -> bool:
        return _https_parts(self._url) is not None

    def read(self) -> int | None:
        if not self.enabled:
            return None
        now = self._clock()
        if now >= self._next:
            try:
                answer = self._check(self._url)
            except Exception:  # noqa: BLE001 - a certificate check must never cost a sample
                log.exception("certificate check failed")
                answer = None
            if answer is None:
                # Keep the last good answer; try again sooner.
                self._next = now + RETRY_AFTER_FAILURE_SEC
            else:
                self.value, self._next = answer, now + CHECK_EVERY_SEC
        return self.value
