"""The traffic counts a collector sends with a sample.

Like the log lines, they are untrusted: they are checked here and, when anything is wrong, DROPPED, never an error, so a
strange count cannot make the collector resend a sample for ever. They become columns of the metrics row.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.redact import sanitize_log_line

MAX_REQUESTS = 10_000_000  # per window; more than any single VPS can serve
MAX_PATH = 200


class TrafficIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    requests: int = Field(ge=0, le=MAX_REQUESTS)
    seconds: int = Field(ge=1, le=3600)
    top_path: str | None = None
    top_path_requests: int = Field(0, ge=0, le=MAX_REQUESTS)

    @model_validator(mode="after")
    def top_is_part_of_the_total(self) -> "TrafficIn":
        if self.top_path_requests > self.requests:
            raise ValueError("the busiest path cannot have more requests than the total")
        return self


def traffic_columns(raw: Any) -> dict[str, Any]:
    """The metrics columns for one sample's traffic. Empty when there is none or it is not acceptable."""
    if raw is None:
        return {}
    try:
        t = TrafficIn.model_validate(raw)
    except ValidationError:
        return {}
    # The path is untrusted text: the query string is removed and secrets are redacted again, whatever the collector did.
    path = sanitize_log_line(t.top_path.split("?", 1)[0], MAX_PATH) if t.top_path else ""
    return {
        "requests": t.requests,
        "request_seconds": t.seconds,
        "top_path": path or None,
        "top_path_requests": t.top_path_requests if path else 0,
    }
