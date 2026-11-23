"""POST /agent/ask: the owner asks the agent a question about one of their sites (the web chat)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.agent.graph import MAX_QUESTION_LENGTH, run_agent
from app.agent.limits import check_quota
from app.agent.llm import AgentLLM, LLMNotConfigured, OpenAILLM, estimate_cost_usd
from app.agent.recorder import RunRecorder
from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.tools.base import ToolContext

router = APIRouter(prefix="/agent", tags=["agent"])


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A little more than the agent keeps, so a long paste is cut by the agent, not rejected.
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH * 2)
    # Which site the question is about. Left out: the account's only active site.
    site_id: UUID | None = None


def get_llm() -> AgentLLM:
    """The model the agent uses. A dependency, so tests can replace it with a scripted one."""
    settings = get_settings()
    try:
        return OpenAILLM(api_key=settings.openai_api_key, model=settings.openai_model)
    except LLMNotConfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The assistant is not set up on this server (no OPENAI_API_KEY).",
        )


def _pick_site(user: CurrentUser, site_id: UUID | None) -> dict:
    """The site to ask about, only if it belongs to the user's tenant and is verified."""
    query = get_supabase().table("sites").select("id,name,status").eq("tenant_id", str(user.tenant_id)).eq("status", "active")
    if site_id is not None:
        query = query.eq("id", str(site_id))
    sites = query.order("created_at").execute().data
    if site_id is not None:
        if not sites:
            # Another account's site and one that does not exist look the same, so ids cannot be probed.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="site not found")
        return sites[0]
    if not sites:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Add and verify a site first, then ask about it.")
    if len(sites) > 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You have more than one site. Open the site you mean, then ask.")
    return sites[0]


@router.post("/ask")
def ask(body: AskIn, user: CurrentUser = Depends(get_current_user), llm: AgentLLM = Depends(get_llm)) -> dict:
    """Run the agent on one question and return the answer with how it was reached.

    The site and tenant come from the database, never from the question. The answer is saved like any run
    (agent_runs and agent_steps), and counts towards the account's limits.
    """
    db = get_supabase()
    site = _pick_site(user, body.site_id)

    decision = check_quota(db, user.tenant_id)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=decision.message,
            headers={"Retry-After": str(max(1, decision.retry_after_s))},
        )

    site_id = UUID(site["id"])
    model = get_settings().openai_model
    result = run_agent(
        body.question,
        ToolContext(db=db, tenant_id=user.tenant_id, site_id=site_id),
        llm,
        recorder=RunRecorder(db, user.tenant_id, site_id, channel="web"),
        site_name=site["name"],
        model=model,
    )
    decision_made = result.decision
    return {
        "run_id": result.run_id,
        "site_id": site["id"],
        "outcome": result.outcome,
        "reply": result.reply,
        "confidence": decision_made.confidence if decision_made else None,
        "causes": [
            {"cause": c.cause, "explanation": c.explanation, "evidence_ids": list(c.evidence_ids)}
            for c in (decision_made.causes if decision_made else ())
        ],
        # The trace shows what was done, never the raw tool data (logs can contain other people's text).
        "steps": [{"index": s.index, "type": s.type, "summary": s.summary, "tool": s.tool, "duration_ms": s.duration_ms} for s in result.steps],
        "evidence": [{"id": eid, "tool": e["tool"], "ok": e["ok"], "summary": e["summary"]} for eid, e in result.evidence.items()],
        "usage": {
            "prompt_tokens": result.usage.prompt_tokens,
            "completion_tokens": result.usage.completion_tokens,
            "approx_cost_usd": estimate_cost_usd(model, result.usage),
        },
    }
