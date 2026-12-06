"""POST /agent/ask: the owner asks the agent a question about one of their sites (the web chat)."""

import asyncio
import json
import logging
from typing import Any, Literal
from uuid import UUID

from collections.abc import Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from app.agent.graph import MAX_QUESTION_LENGTH, run_agent
from app import owner_commands
from app.agent.limits import check_quota
from app import ai_settings
from app.agent.llm import AgentLLM, LLMNotConfigured, OpenAILLM, estimate_cost_usd
from app.agent.recorder import RunRecorder
from app.agent.schemas import AgentResult, TraceStep
from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.tools.base import ToolContext

log = logging.getLogger("watchdog.agent")

router = APIRouter(prefix="/agent", tags=["agent"])


class Turn(BaseModel):
    """One earlier message of the chat, so a follow-up such as "and the memory?" can be understood."""

    model_config = ConfigDict(extra="forbid")
    role: Literal["owner", "assistant"]
    text: str = Field(max_length=1000)


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A little more than the agent keeps, so a long paste is cut by the agent, not rejected.
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH * 2)
    # Which site the question is about. Left out: the account's only active site.
    site_id: UUID | None = None
    # The last turns of the conversation, oldest first. The agent keeps only the last few and cuts long ones.
    history: list[Turn] = Field(default_factory=list, max_length=12)


def get_llm(tenant_id: UUID | None = None) -> AgentLLM:
    """The model the agent uses. A dependency, so tests can replace it with a scripted one.

    With a tenant it is the provider and the model that account chose in the dashboard (the key comes from the server's environment);
    without one it is the server's default (OpenAI, OPENAI_MODEL)."""
    settings = get_settings()
    try:
        if tenant_id is None:
            return OpenAILLM(api_key=settings.openai_api_key, model=settings.openai_model)
        return ai_settings.llm_for(get_supabase(), tenant_id)
    except LLMNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"The assistant is not set up on this server ({exc}). Add the key to the server's .env, or pick another provider in Settings.",
        )


def make_llm(provider: Callable[..., AgentLLM], tenant_id: UUID) -> AgentLLM:
    """The model for an account. The real `get_llm` is told the account; a replacement (a test's scripted model) is called as it is."""
    return provider(tenant_id) if provider is get_llm else provider()


def llm_provider(request: Request) -> Callable[[], AgentLLM]:
    """The way to get the model, WITHOUT getting it yet.

    A message that is only an owner command (approve, reject, pending, status, help) needs no model, so it must work on a
    server that has no OpenAI key and must not cost a call. The model is fetched, and `get_llm` may refuse with 503, only
    when the message really is a question. A test that replaces `get_llm` still works, because its replacement is used."""
    return request.app.dependency_overrides.get(get_llm, get_llm)


def _command_answer(reply: owner_commands.OwnerReply) -> dict:
    """The answer to an owner command, in the same shape as an answer of the assistant (and with the waiting requests)."""
    return {
        "run_id": None, "site_id": None, "outcome": "command", "reply": reply.text, "confidence": None, "causes": [], "steps": [], "evidence": [],
        "requests": reply.requests, "usage": {"prompt_tokens": 0, "completion_tokens": 0, "approx_cost_usd": 0.0},
    }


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


def _step_payload(s: TraceStep) -> dict[str, Any]:
    # The trace shows what was done, never the raw tool data (logs can contain other people's text).
    return {"index": s.index, "type": s.type, "summary": s.summary, "tool": s.tool, "duration_ms": s.duration_ms}


def _prepare(body: AskIn, user: CurrentUser) -> tuple[Any, dict]:
    """Everything that can be refused is refused BEFORE the agent starts (and before a stream opens): the site, the limits."""
    db = get_supabase()
    site = _pick_site(user, body.site_id)
    decision = check_quota(db, user.tenant_id)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=decision.message,
            headers={"Retry-After": str(max(1, decision.retry_after_s))},
        )
    return db, site


def _run(body: AskIn, user: CurrentUser, llm: AgentLLM, db: Any, site: dict, on_step=None) -> AgentResult:
    return run_agent(
        body.question,
        ToolContext(db=db, tenant_id=user.tenant_id, site_id=UUID(site["id"])),
        llm,
        recorder=RunRecorder(db, user.tenant_id, UUID(site["id"]), channel="web"),
        site_name=site["name"],
        model=getattr(llm, "model", None) or get_settings().openai_model,
        on_step=on_step,
        history=[(turn.role, turn.text) for turn in body.history],
    )


@router.post("/ask")
def ask(body: AskIn, user: CurrentUser = Depends(get_current_user), provider: Callable[[], AgentLLM] = Depends(llm_provider)) -> dict:
    """Run the agent on one question and return the answer with how it was reached.

    The site and tenant come from the database, never from the question. The answer is saved like any run
    (agent_runs and agent_steps), and counts towards the account's limits.
    """
    handled = owner_commands.handle(get_supabase(), user, body.question)
    if handled is not None:
        run_id = owner_commands.record(get_supabase(), user, body.question, handled, channel="web", site_id=body.site_id)
        return {**_command_answer(handled), "run_id": run_id}
    llm = make_llm(provider, user.tenant_id)
    db, site = _prepare(body, user)
    return _answer(_run(body, user, llm, db, site), site, db, user, model=getattr(llm, "model", None))


@router.post("/ask/stream")
async def ask_stream(body: AskIn, user: CurrentUser = Depends(get_current_user), provider: Callable[[], AgentLLM] = Depends(llm_provider)) -> EventSourceResponse:
    """The same as /agent/ask, but the steps are sent as they happen (server-sent events), then the whole answer.

    Events: `step` (one trace step), then `done` (the same body as /agent/ask) or `error`. A site that is not the user's
    and a used-up limit are refused with the usual status BEFORE the stream opens, so nothing starts for them. If the
    browser goes away the run still finishes and is recorded, because it cannot be called back.
    """
    handled = owner_commands.handle(get_supabase(), user, body.question)
    if handled is not None:
        run_id = owner_commands.record(get_supabase(), user, body.question, handled, channel="web", site_id=body.site_id)

        # A command needs no model and no steps: the one `done` event is the whole answer.
        async def only_answer():
            yield {"event": "done", "data": json.dumps({**_command_answer(handled), "run_id": run_id})}

        return EventSourceResponse(only_answer(), headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    llm = make_llm(provider, user.tenant_id)
    db, site = _prepare(body, user)
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def push(kind: str, data: Any) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (kind, data))

    def work() -> None:
        try:
            result = _run(body, user, llm, db, site, on_step=lambda step: push("step", _step_payload(step)))
            push("done", _answer(result, site, db, user, model=getattr(llm, "model", None)))
        except Exception:
            # `run_agent` does not raise, but the stream must always end properly.
            log.exception("the streamed agent run failed")
            push("error", {"message": "The assistant could not answer just now."})
        finally:
            push("end", None)

    async def events():
        task = asyncio.create_task(asyncio.to_thread(work))
        try:
            while True:
                kind, data = await queue.get()
                if kind == "end":
                    break
                yield {"event": kind, "data": json.dumps(data)}
        finally:
            # Keep a reference until the run is over, so it is not collected half way.
            task.add_done_callback(lambda _: None)

    return EventSourceResponse(events(), headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _answer(result: AgentResult, site: dict, db: Any = None, user: CurrentUser | None = None, model: str | None = None) -> dict:
    model = model or get_settings().openai_model
    decision_made = result.decision
    # The requests this run asked for, so the chat can show the same Approve and Reject buttons WhatsApp would.
    requests: list[dict] = []
    if result.outcome == "action_proposed" and result.run_id and db is not None and user is not None:
        try:
            requests = owner_commands.waiting(db, user.tenant_id, datetime.now(timezone.utc), run_id=result.run_id)
        except Exception:  # noqa: BLE001 - the answer is still good without the buttons
            log.exception("could not list the requests of a run")
    return {
        "requests": requests,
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
        "steps": [_step_payload(s) for s in result.steps],
        "evidence": [{"id": eid, "tool": e["tool"], "ok": e["ok"], "summary": e["summary"]} for eid, e in result.evidence.items()],
        "usage": {
            "prompt_tokens": result.usage.prompt_tokens,
            "completion_tokens": result.usage.completion_tokens,
            "approx_cost_usd": estimate_cost_usd(model, result.usage),
        },
    }
