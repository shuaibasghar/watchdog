"""POST /incidents/{id}/diagnose: the owner asks the agent to investigate an incident the rules opened.

The rules open an incident from numbers alone (CPU above 90% five times, the site not answering...). They do not say WHY. This runs the
same agent as the chat (Classifier → Investigator with its tools → Ranker → Confidence gate → Policy check → Critic → Reply writer) with the
incident and what the rule saw as the question. The run is saved with the incident (channel "incident"), so the incident page shows every
step and tool, and the result is written to `incidents.diagnosis` (the likely cause, how sure, how much evidence, the explanation).

It is asked for by the owner (a button), not started by itself for every incident: each run costs model tokens, and an incident that
clears in a minute rarely needs one. Nothing is run on the server: an action the agent proposes still waits for the owner's approval.
"""

import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.agent.graph import run_agent
from app.agent.limits import check_quota
from app.agent.llm import AgentLLM
from app.agent.recorder import RunRecorder
from app.agent.schemas import AgentResult
from app.agent_api import llm_provider, make_llm
from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.tools.base import ToolContext

log = logging.getLogger("watchdog.incidents")

router = APIRouter(prefix="/incidents", tags=["incidents"])

MAX_EVIDENCE_CHARS = 600


def build_question(incident: dict) -> str:
    """What the agent is asked: the incident, what the rule measured, and what is wanted back."""
    evidence = incident.get("evidence")
    seen = json.dumps(evidence, separators=(", ", ": "), default=str)[:MAX_EVIDENCE_CHARS] if evidence else "nothing recorded"
    state = "is still open" if incident.get("status") != "resolved" else "was resolved"
    # Worded as a "why" question, and without the words that send a message to a single tool (logs, updates, expiry), so the
    # agent investigates and ranks causes instead of only showing one tool's output.
    return (
        f"Why did this happen? An incident {state}: {incident.get('title') or incident.get('type')}. "
        f"What the monitoring rule measured: {seen}. Find the root cause with your tools (processes, containers, metrics, recent errors), "
        "say what the evidence shows and what I should do about it."
    )


def diagnosis_of(result: AgentResult, now: datetime) -> dict[str, Any]:
    """What is saved on the incident, in the shape the dashboard reads (likelyCause, confidence, evidenceCount), plus the details."""
    decision = result.decision
    causes = list(decision.causes) if decision else []
    # A cause is named only when the confidence gate let it through; otherwise the diagnosis says "unsure" (never a guess).
    top = causes[0] if causes and decision and decision.outcome == "answered" else None
    return {
        "likelyCause": top.cause if top else None,
        "confidence": (decision.confidence if decision and decision.confidence else "unsure") if top else "unsure",
        "evidenceCount": len(result.evidence),
        "explanation": top.explanation if top else (decision.reason if decision else None),
        "otherCauses": [c.cause for c in causes if c is not top],
        "toolCalls": result.tool_calls,
        "reply": result.reply,
        "runId": result.run_id,
        "outcome": result.outcome,
        "diagnosedAt": now.isoformat(),
    }


@router.post("/{incident_id}/diagnose")
def diagnose(incident_id: UUID, user: CurrentUser = Depends(get_current_user), provider: Callable[[], AgentLLM] = Depends(llm_provider)) -> dict:
    db = get_supabase()
    rows = (
        db.table("incidents").select("id,site_id,type,title,status,evidence").eq("id", str(incident_id)).eq("tenant_id", str(user.tenant_id))
        .limit(1).execute().data
    )
    if not rows:
        # Another account's incident and one that does not exist look the same.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="incident not found")
    incident = rows[0]
    sites = db.table("sites").select("id,name,status").eq("id", incident["site_id"]).eq("tenant_id", str(user.tenant_id)).limit(1).execute().data
    if not sites or sites[0].get("status") != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The site of this incident is not verified, so the agent cannot look at it.")
    site = sites[0]

    decision = check_quota(db, user.tenant_id)
    if not decision.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=decision.message, headers={"Retry-After": str(max(1, decision.retry_after_s))})

    llm = make_llm(provider, user.tenant_id)
    result = run_agent(
        build_question(incident),
        ToolContext(db=db, tenant_id=user.tenant_id, site_id=UUID(site["id"])),
        llm,
        recorder=RunRecorder(db, user.tenant_id, UUID(site["id"]), channel="incident", incident_id=incident_id),
        site_name=site["name"],
        model=getattr(llm, "model", None) or get_settings().openai_model,
    )
    saved = diagnosis_of(result, datetime.now(timezone.utc))
    if result.outcome != "error":
        try:
            db.table("incidents").update({"diagnosis": saved}).eq("id", str(incident_id)).eq("tenant_id", str(user.tenant_id)).execute()
        except Exception:
            log.exception("could not save the diagnosis of incident %s", incident_id)
    return {"diagnosis": saved, "run_id": result.run_id, "outcome": result.outcome, "reply": result.reply}
