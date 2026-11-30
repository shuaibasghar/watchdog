import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field, field_validator

from app.db.client import get_supabase
from app.deps import AuthUser, get_auth_user
from app.phone_numbers import taken_elsewhere

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

UNIQUE_VIOLATION = "23505"
MAX_NAME_LENGTH = 80
# E.164: a plus sign, a country code that does not start with 0, 8 to 15 digits in total.
PHONE_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
PHONE_HINT = "enter the WhatsApp number with the country code, for example +923001234567"


def clean_text(value: str, what: str) -> str:
    """Trim, collapse repeated spaces, and reject empty, too long or non-printable text."""
    value = " ".join(value.split())
    if not value:
        raise ValueError(f"{what} is required")
    if len(value) > MAX_NAME_LENGTH:
        raise ValueError(f"{what} must be at most {MAX_NAME_LENGTH} characters")
    if any(not ch.isprintable() for ch in value):
        raise ValueError(f"{what} contains characters that are not allowed")
    return value


def normalize_phone(raw: str) -> str:
    """Return the number in E.164 form, or raise ValueError.

    Spaces, dashes, dots and brackets are removed, and a leading 00 becomes +. A number without
    a country code (like 0300 1234567) is refused: it cannot be told apart from other countries.
    """
    value = re.sub(r"[\s().-]", "", raw or "")
    if value.startswith("00"):
        value = "+" + value[2:]
    if not PHONE_RE.fullmatch(value):
        raise ValueError(PHONE_HINT)
    return value


class OnboardingIn(BaseModel):
    full_name: str = Field(max_length=MAX_NAME_LENGTH * 2)
    # Optional for now: the number and its code check are on hold. Empty or missing means "no number yet".
    phone: str | None = Field(None, max_length=40)
    # Needed only when the user has no organization yet; ignored if they already have one.
    organization_name: str | None = Field(None, max_length=MAX_NAME_LENGTH * 2)

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str) -> str:
        return clean_text(value, "name")

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None and value.strip() else None

    @field_validator("organization_name")
    @classmethod
    def check_organization(cls, value: str | None) -> str | None:
        return clean_text(value, "organization name") if value is not None else None


@router.post("", status_code=status.HTTP_201_CREATED)
def complete_onboarding(body: OnboardingIn, user: AuthUser = Depends(get_auth_user)) -> dict:
    """Finish onboarding: create the user's organization (if they have none) and save their profile.

    Needs only a login, not a tenant (this is what creates it). A user owns one tenant in v1.
    """
    db = get_supabase()
    user_id = str(user.id)

    members = db.table("tenant_members").select("tenant_id").eq("user_id", user_id).limit(1).execute().data
    profiles = db.table("profiles").select("user_id").eq("user_id", user_id).limit(1).execute().data
    if members and profiles:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="onboarding is already complete")

    tenant_id = members[0]["tenant_id"] if members else None
    if tenant_id is None:
        if body.organization_name is None:
            raise HTTPException(status_code=422, detail="organization name is required")
        tenant_id = _create_tenant(body.organization_name, user_id)

    if not profiles:
        if body.phone and taken_elsewhere(db, body.phone, user_id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This WhatsApp number is already used by another account.")
        # A number the person typed is taken as confirmed: there is no code step (the dashboard never shows "not verified").
        stamp = datetime.now(timezone.utc).isoformat() if body.phone else None
        try:
            db.table("profiles").insert({"user_id": user_id, "full_name": body.full_name, "phone": body.phone, "phone_verified_at": stamp}).execute()
        except APIError as exc:
            if exc.code == UNIQUE_VIOLATION:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="onboarding is already complete")
            raise
        # If this insert fails after the tenant was created, the user simply sees the form again
        # (without the organization field) and can retry; nothing needs rolling back.

    return {"tenant_id": tenant_id}


def _create_tenant(name: str, user_id: str) -> str:
    db = get_supabase()
    tenant = db.table("tenants").insert({"name": name}).execute().data[0]
    try:
        db.table("tenant_members").insert({"tenant_id": tenant["id"], "user_id": user_id, "role": "owner"}).execute()
    except Exception as exc:
        # Do not leave an empty tenant behind. If two requests raced, the unique index on
        # (user_id) for owners lets only one membership in; the loser lands here.
        db.table("tenants").delete().eq("id", tenant["id"]).execute()
        if isinstance(exc, APIError) and exc.code == UNIQUE_VIOLATION:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="onboarding is already complete")
        raise
    return tenant["id"]
