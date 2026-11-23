"""The state shown for a site: up, down, degraded, unknown or unverified.

The dashboard works out the same state in `apps/web/src/lib/live/mappers.ts`. Keep the two the
same: not verified first, then a silent collector (unknown, never down), then the incidents the
rule engine opened. One failed check is not "down" yet, because the rule needs three in a row.
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, TypeAdapter

from app.rules.thresholds import DEFAULT_THRESHOLDS

_timestamp = TypeAdapter(AwareDatetime)

STATES = ("up", "down", "degraded", "unknown", "unverified")


def parse_timestamp(value: str | datetime) -> datetime:
    return value if isinstance(value, datetime) else _timestamp.validate_python(value)


def collector_age_seconds(status_row: dict[str, Any] | None, now: datetime) -> float | None:
    """Seconds since the collector last reported, or None if it never did."""
    if not status_row or not status_row.get("updated_at"):
        return None
    return max(0.0, (now - parse_timestamp(status_row["updated_at"])).total_seconds())


def derive_site_state(
    *,
    site_status: str,
    status_row: dict[str, Any] | None,
    open_incident_types: Iterable[str],
    now: datetime,
    silent_after_sec: int = DEFAULT_THRESHOLDS.silent_after_sec,
) -> str:
    if site_status != "active":
        return "unverified"
    age = collector_age_seconds(status_row, now)
    if age is None or age > silent_after_sec:
        return "unknown"
    types = set(open_incident_types)
    if "site_down" in types:
        return "down"
    if "slow_response" in types:
        return "degraded"
    assert status_row is not None
    if status_row.get("is_up") is None:
        return "unknown"
    return "up"
