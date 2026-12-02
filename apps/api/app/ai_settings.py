"""Which language model the assistant uses: the provider and the model, chosen by the owner in the dashboard.

Stored on the tenant (`tenants.ai_settings`: {"provider": ..., "model": ...}). The API KEYS are never stored or shown: they come from
the server's environment (OPENAI_API_KEY, ANTHROPIC_API_KEY). The model is any name the provider accepts (a list of common ones is
offered, and a name can be typed), so a new model needs no code change. A stored value that is not valid is ignored and the default
(OpenAI with OPENAI_MODEL) is used: a bad value in the database must not stop the assistant.
"""

import logging
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.agent.llm import AgentLLM, AnthropicLLM, LLMNotConfigured, OpenAILLM
from app.config import Settings, get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user

log = logging.getLogger("watchdog.ai")

MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$")

# Common models, to pick from. Not a limit: any name the provider accepts can be typed. Check a name against the provider's own list.
PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI", "key_setting": "openai_api_key", "key_env": "OPENAI_API_KEY",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-nano", "gpt-4.1-mini", "gpt-4.1"],
    },
    "anthropic": {
        "label": "Anthropic (Claude)", "key_setting": "anthropic_api_key", "key_env": "ANTHROPIC_API_KEY",
        "models": ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"],
    },
}


def configured(provider: str, settings: Settings) -> bool:
    spec = PROVIDERS.get(provider)
    return bool(spec and getattr(settings, spec["key_setting"], ""))


def default_choice(settings: Settings) -> dict[str, str]:
    return {"provider": "openai", "model": settings.openai_model}


def valid_choice(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    provider, model = raw.get("provider"), raw.get("model")
    if provider in PROVIDERS and isinstance(model, str) and MODEL_NAME.match(model):
        return {"provider": provider, "model": model}
    return None


def load(db: Any, tenant_id: UUID | str, settings: Settings | None = None) -> dict[str, str]:
    """The account's choice, or the default when nothing valid is stored."""
    settings = settings or get_settings()
    try:
        rows = db.table("tenants").select("ai_settings").eq("id", str(tenant_id)).limit(1).execute().data
    except Exception:  # noqa: BLE001 - a missing column (migration not pushed yet) or a database blip must not stop the assistant
        log.warning("could not read the AI settings; the default is used")
        return default_choice(settings)
    return valid_choice(rows[0].get("ai_settings") if rows else None) or default_choice(settings)


def build(choice: dict[str, str], settings: Settings | None = None) -> AgentLLM:
    """The model for a choice, with the key from the environment. Raises LLMNotConfigured when that provider has no key."""
    settings = settings or get_settings()
    if choice["provider"] == "anthropic":
        return AnthropicLLM(api_key=settings.anthropic_api_key, model=choice["model"])
    return OpenAILLM(api_key=settings.openai_api_key, model=choice["model"])


def llm_for(db: Any, tenant_id: UUID | str) -> AgentLLM:
    return build(load(db, tenant_id))


# ---- the endpoints

router = APIRouter(prefix="/settings", tags=["settings"])


class AiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai", "anthropic"]
    model: str = Field(min_length=1, max_length=80, pattern=MODEL_NAME.pattern)


def _view(choice: dict[str, str], settings: Settings) -> dict[str, Any]:
    return {
        **choice,
        # Which providers can be used on this server (a key is set), never the key itself.
        "providers": [
            {"id": pid, "label": spec["label"], "models": spec["models"], "configured": configured(pid, settings), "key_env": spec["key_env"]}
            for pid, spec in PROVIDERS.items()
        ],
    }


@router.get("/ai")
def read_ai(user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    return _view(load(get_supabase(), user.tenant_id, settings), settings)


@router.put("/ai")
def change_ai(body: AiIn, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    if not configured(body.provider, settings):
        env = PROVIDERS[body.provider]["key_env"]
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{env} is not set on the server, so {PROVIDERS[body.provider]['label']} cannot be used yet. Add it to the server's .env and restart the API.")
    choice = {"provider": body.provider, "model": body.model}
    db = get_supabase()
    db.table("tenants").update({"ai_settings": choice}).eq("id", str(user.tenant_id)).execute()
    return _view(choice, settings)


__all__ = ["router", "load", "build", "llm_for", "LLMNotConfigured"]
