from datetime import datetime, timedelta, timezone

from pydantic import AwareDatetime, BaseModel, Field, field_validator

# A collector clock slightly ahead of ours is normal; far ahead means a broken clock.
MAX_CLOCK_SKEW = timedelta(minutes=5)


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

    @field_validator("collected_at")
    @classmethod
    def not_in_the_future(cls, value: datetime) -> datetime:
        if value > datetime.now(timezone.utc) + MAX_CLOCK_SKEW:
            raise ValueError("collected_at is in the future")
        return value
