from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

# A collector clock slightly ahead of ours is normal; far ahead means a broken clock.
MAX_CLOCK_SKEW = timedelta(minutes=5)
# The collector keeps at most an hour of samples while the API is unreachable (120 of them), so a sample older than a day is
# a broken clock or a replay, not a delayed sample. (The database drops metrics after 14 days anyway.)
MAX_SAMPLE_AGE = timedelta(days=1)


MAX_SERVICES = 50
# A sample carries at most 50 error lines from a normal collector; this is only the limit for an abusive one. Each line is
# checked on its own when it is stored, so one bad line is dropped instead of refusing the whole sample.
MAX_LOG_LINES = 500
MAX_UPTIME_SECONDS = 10 * 365 * 86400


class ServiceIn(BaseModel):
    """A container or PM2 process the collector reports. The same name rule as the allowed list, so a name that is
    reported can also be allowed (and a strange one is refused here instead of being stored)."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
    kind: Literal["container", "pm2"]
    state: Literal["running", "restarting", "stopped"]
    health: Literal["healthy", "unhealthy", "starting"] | None = None
    uptime_seconds: int | None = Field(None, ge=0, le=MAX_UPTIME_SECONDS)
    restarts: int = Field(0, ge=0, le=1_000_000)
    # The image of a container (nginx:1.27). Only a plain name is accepted.
    image: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,119}$")


ERROR_KINDS = frozenset({"timeout", "dns", "refused", "tls", "redirects", "deadline", "bad_url", "other"})


class MetricsIn(BaseModel):
    """One metrics sample sent by the collector. Every measurement is optional because
    a failed check (for example the site is down) can leave some values missing."""

    # Timezone is required so the sample time is never ambiguous.
    collected_at: AwareDatetime
    cpu_percent: float | None = Field(None, ge=0, le=100)
    cpu_steal_percent: float | None = Field(None, ge=0, le=100)
    cpu_iowait_percent: float | None = Field(None, ge=0, le=100)
    ram_percent: float | None = Field(None, ge=0, le=100)
    disk_percent: float | None = Field(None, ge=0, le=100)
    response_time_ms: int | None = Field(None, ge=0)
    http_status: int | None = Field(None, ge=100, le=599)
    is_up: bool | None = None
    # Why the check got no answer. A word this API does not know (from a newer collector) becomes "other" rather than
    # costing the sample.
    error_kind: str | None = None
    # Days left on the TLS certificate (-1 = expired). A value outside -1..3650 becomes None rather than costing the sample.
    ssl_days_left: int | None = None
    # Left out when the collector could not read Docker or PM2, so the API keeps what it knew. An empty list means
    # "I looked and found none".
    services: list[ServiceIn] | None = Field(None, max_length=MAX_SERVICES)
    # Error lines of the web server and the containers, already cleaned by the collector. Left out when there are none.
    logs: list[Any] | None = Field(None, max_length=MAX_LOG_LINES)
    # Request counts of the window, from the access log. Kept loose here and checked in traffic_store, so a strange value
    # is dropped and never costs the sample.
    traffic: Any = None
    # What the collector found on the server, sent now and then. Kept loose here and checked in environment_store.
    environment: Any = None
    # Package updates waiting on the server, sent now and then. Kept loose here and checked in updates_store.
    updates: Any = None
    # The website's own libraries (names and versions from its lock files), sent now and then. Checked in libraries_store.
    libraries: Any = None
    # What the collector learned about how the app is deployed (runbook names and their commands in words). Checked in runbooks_store.
    runbooks: Any = None

    @field_validator("error_kind")
    @classmethod
    def known_error_kind(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value if value in ERROR_KINDS else "other"

    @field_validator("ssl_days_left")
    @classmethod
    def sane_certificate_days(cls, value: int | None) -> int | None:
        return value if value is not None and -1 <= value <= 3650 else None

    @field_validator("services")
    @classmethod
    def unique_names(cls, services: list[ServiceIn] | None) -> list[ServiceIn] | None:
        if services is not None and len({s.name for s in services}) != len(services):
            raise ValueError("a service is listed twice")
        return services

    @field_validator("collected_at", mode="before")
    @classmethod
    def written_as_text(cls, value: Any) -> Any:
        # A number would be read as seconds since 1970 and accepted: the collector always sends an ISO time as text.
        if not isinstance(value, (str, datetime)):
            raise ValueError("collected_at must be a time written as text, for example 2026-11-05T12:00:00+00:00")
        return value

    @field_validator("collected_at")
    @classmethod
    def not_in_the_future(cls, value: datetime) -> datetime:
        now = datetime.now(timezone.utc)
        if value > now + MAX_CLOCK_SKEW:
            raise ValueError("collected_at is in the future")
        if value < now - MAX_SAMPLE_AGE:
            raise ValueError("collected_at is more than a day old")
        return value
