"""The traffic counts a collector sends with a sample.

Like the log lines, they are untrusted: they are checked here and, when anything is wrong, DROPPED, never an error, so a
strange count cannot make the collector resend a sample for ever. They become columns of the metrics row.
"""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.redact import sanitize_log_line

MAX_REQUESTS = 10_000_000  # per window; more than any single VPS can serve
MAX_PATH = 200
MAX_ENDPOINTS = 30
METHOD = re.compile(r"^[A-Z]{3,10}$")


class EndpointIn(BaseModel):
    """One (method, path) pair of a sample and how its requests were answered."""

    model_config = ConfigDict(extra="ignore")
    method: str
    path: str = Field(min_length=1, max_length=1000)
    requests: int = Field(ge=1, le=MAX_REQUESTS)
    ok: int = Field(0, ge=0, le=MAX_REQUESTS)
    client_errors: int = Field(0, ge=0, le=MAX_REQUESTS)
    server_errors: int = Field(0, ge=0, le=MAX_REQUESTS)

    @model_validator(mode="after")
    def parts_fit_the_total(self) -> "EndpointIn":
        if not METHOD.match(self.method) or self.ok + self.client_errors + self.server_errors > self.requests:
            raise ValueError("the answers cannot be more than the requests")
        return self


class TrafficIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    requests: int = Field(ge=0, le=MAX_REQUESTS)
    seconds: int = Field(ge=1, le=3600)
    top_path: str | None = None
    top_path_requests: int = Field(0, ge=0, le=MAX_REQUESTS)
    endpoints: Any = None  # checked on its own: a bad list must not drop the counts

    @model_validator(mode="after")
    def top_is_part_of_the_total(self) -> "TrafficIn":
        if self.top_path_requests > self.requests:
            raise ValueError("the busiest path cannot have more requests than the total")
        return self


def endpoint_list(raw: Any, total: int) -> list[dict[str, Any]] | None:
    """The endpoints of a sample, cleaned; None (store nothing) when the list is not acceptable as a whole."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_ENDPOINTS:
        return None
    out, seen = [], set()
    for item in raw:
        try:
            e = EndpointIn.model_validate(item)
        except ValidationError:
            return None
        path = sanitize_log_line(e.path.split("?", 1)[0], MAX_PATH)
        if not path or (e.method, path) in seen or e.requests > total:
            return None
        seen.add((e.method, path))
        out.append({"method": e.method, "path": path, "requests": e.requests, "ok": e.ok, "client_errors": e.client_errors, "server_errors": e.server_errors})
    return out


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
    columns: dict[str, Any] = {
        "requests": t.requests,
        "request_seconds": t.seconds,
        "top_path": path or None,
        "top_path_requests": t.top_path_requests if path else 0,
    }
    endpoints = endpoint_list(t.endpoints, t.requests)
    if endpoints:
        columns["top_endpoints"] = endpoints
    return columns
