"""Optional per-account limits on the agent. By default there are NONE: every question is answered.

Each limit is switched on from the server env (AGENT_DAILY_TOKENS, AGENT_PER_MINUTE, AGENT_CONCURRENT; 0 or unset = off).
Counted from the saved runs (`agent_runs`), so a limit, when on, holds across restarts and across several API processes. Two
requests that arrive at the same instant can both pass: the limits are a guard against runaway use, not an exact meter.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class Quota:
    per_minute: int = 0  # questions started in the last 60 seconds; 0 = no limit
    concurrent: int = 0  # runs still going (a run older than 2 minutes counts as dead); 0 = no limit
    daily_tokens: int = 0  # prompt and answer tokens since midnight UTC; 0 = no limit


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    code: str = "ok"
    message: str = ""
    retry_after_s: int = 0


STALE_RUN = timedelta(minutes=2)


def default_quota() -> Quota:
    from app.config import get_settings

    s = get_settings()
    return Quota(per_minute=max(0, s.agent_per_minute), concurrent=max(0, s.agent_concurrent), daily_tokens=max(0, s.agent_daily_tokens))


def check_quota(db: Any, tenant_id: UUID, now: datetime | None = None, quota: Quota | None = None) -> QuotaDecision:
    quota = quota or default_quota()
    now = now or datetime.now(timezone.utc)
    tenant = str(tenant_id)

    if quota.daily_tokens > 0:
        midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        today = db.table("agent_runs").select("prompt_tokens,completion_tokens").eq("tenant_id", tenant).gte("started_at", midnight.isoformat()).execute().data
        used = sum((r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0) for r in today)
        if used >= quota.daily_tokens:
            wait = int((midnight + timedelta(days=1) - now).total_seconds())
            return QuotaDecision(False, "daily_limit", "The daily limit for questions to the assistant is used up. It resets at midnight UTC.", wait)

    if quota.per_minute > 0:
        last_minute = (
            db.table("agent_runs").select("id", count="exact").eq("tenant_id", tenant).gte("started_at", (now - timedelta(seconds=60)).isoformat()).execute().count
        )
        if (last_minute or 0) >= quota.per_minute:
            return QuotaDecision(False, "too_many_questions", "Too many questions in a minute. Wait a little and ask again.", 30)

    if quota.concurrent > 0:
        running = (
            db.table("agent_runs").select("id", count="exact").eq("tenant_id", tenant).eq("status", "running")
            .gte("started_at", (now - STALE_RUN).isoformat()).execute().count
        )
        if (running or 0) >= quota.concurrent:
            return QuotaDecision(False, "busy", "The assistant is still answering your earlier questions. Wait for them to finish.", 10)

    return QuotaDecision(True)
