"""When does a site's domain name expire? Asked of the registry's public RDAP service.

Only the host name of a verified site is sent (a public name, already in DNS), to the RDAP server that IANA's public list
names for its top-level domain. The name is checked label by label before it goes into an address, and every fetch goes
through `net_guard`. A lookup that fails is a failure, not "no expiry": the caller tries again later.
"""

import re
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from app.net_guard import fetch_json

BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
BOOTSTRAP_TTL_SEC = 24 * 3600
MAX_CANDIDATES = 4  # a.b.shop.co.uk -> a.b.shop.co.uk, b.shop.co.uk, shop.co.uk, co.uk
LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

Fetch = Callable[[str], tuple[int, Any]]


class LookupFailed(Exception):
    """The registry could not be asked or gave an answer that cannot be used. Try again later."""


def candidates(hostname: str) -> list[str]:
    """The names to try, longest first: the registered name is somewhere between the host and the last two labels."""
    labels = hostname.strip().rstrip(".").lower().split(".")
    if len(labels) < 2 or not all(LABEL.match(label) for label in labels) or len(".".join(labels)) > 253:
        return []
    return [".".join(labels[i:]) for i in range(0, len(labels) - 1)][:MAX_CANDIDATES]


def parse_expiry(body: Any) -> datetime | None:
    """The expiration date in an RDAP domain reply, or None when it has none."""
    events = body.get("events") if isinstance(body, dict) else None
    if not isinstance(events, list):
        return None
    for event in events:
        if isinstance(event, dict) and event.get("eventAction") == "expiration" and isinstance(event.get("eventDate"), str):
            try:
                when = datetime.fromisoformat(event["eventDate"].replace("Z", "+00:00"))
            except ValueError:
                continue
            return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return None


class RdapLookup:
    def __init__(self, fetch: Fetch = fetch_json, clock: Callable[[], float] = time.monotonic):
        self._fetch, self._clock = fetch, clock
        self._servers: dict[str, str] = {}
        self._loaded_at: float | None = None

    def _bootstrap(self) -> dict[str, str]:
        now = self._clock()
        if self._loaded_at is not None and now - self._loaded_at < BOOTSTRAP_TTL_SEC:
            return self._servers
        try:
            status, body = self._fetch(BOOTSTRAP_URL)
        except Exception as exc:  # noqa: BLE001 - an unsafe address, an httpx error or anything else from the fetch
            raise LookupFailed("the list of RDAP servers could not be read") from exc
        services = body.get("services") if isinstance(body, dict) else None
        if status != 200 or not isinstance(services, list):
            raise LookupFailed("the list of RDAP servers is not usable")
        servers: dict[str, str] = {}
        for entry in services:
            try:
                tlds, urls = entry
                https = next(u for u in urls if isinstance(u, str) and u.startswith("https://"))
            except (TypeError, ValueError, StopIteration):
                continue
            for tld in tlds:
                if isinstance(tld, str):
                    servers[tld.lower()] = https if https.endswith("/") else https + "/"
        if not servers:
            raise LookupFailed("the list of RDAP servers is empty")
        self._servers, self._loaded_at = servers, now
        return servers

    def expiry(self, hostname: str) -> datetime | None:
        """When the registered domain of `hostname` expires; None when the registry has no date for it."""
        names = candidates(hostname)
        if not names:
            return None
        base = self._bootstrap().get(names[0].rsplit(".", 1)[-1])
        if base is None:
            return None  # a top-level domain without an RDAP service
        for name in names:
            try:
                status, body = self._fetch(f"{base}domain/{name}")
            except Exception as exc:  # noqa: BLE001
                raise LookupFailed("the registry could not be asked") from exc
            if status == 404:
                continue  # not a registered name: a shorter one is
            if status != 200:
                raise LookupFailed(f"the registry answered {status}")
            return parse_expiry(body)
        return None
