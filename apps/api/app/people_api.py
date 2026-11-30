"""The people of an account: who gets alerts, and who may approve an action by WhatsApp.

A person is a WhatsApp number with a name and a role (owner: may approve, viewer: only gets alerts). The logged-in owners come
from their profile (their number is the one they gave when they signed up); anyone else is a contact added here. A number only
counts, for alerts and above all for approvals, after the person has confirmed a code that was sent to it.

The code goes out through `PhoneSender`. WhatsApp sending is not built yet, so the default sender says it is not set up; the
settings flag DEV_SHOW_PHONE_CODES=true makes the API answer with the code itself so the screens can be used while developing.
It must never be set on a server that real people use.
"""

import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from app.config import get_settings
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.onboarding import clean_text, normalize_phone
from app.phone_numbers import taken_elsewhere
from app.security import hash_token

log = logging.getLogger("watchdog.people")

router = APIRouter(prefix="/people", tags=["people"])

MAX_PEOPLE = 20
CODE_LIFETIME = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
MAX_TRIES = 5
MAX_CODES_PER_HOUR = 5
UNIQUE_VIOLATION = "23505"


class NotConfigured(Exception):
    """A code cannot be sent because WhatsApp sending is not set up."""


class PhoneSender(Protocol):
    def __call__(self, phone: str, code: str) -> None: ...


def default_sender(phone: str, code: str) -> None:
    # The WhatsApp message with the code is part of the WhatsApp work, which is not built yet.
    raise NotConfigured("WhatsApp is not set up on this server yet, so a code cannot be sent.")


def get_sender() -> PhoneSender:
    """A dependency, so tests can replace the sender."""
    return default_sender


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(max_length=160)
    phone: StrictStr = Field(max_length=40)
    # Not shown or chosen any more: everyone added here gets alerts. Kept so older clients that still send it keep working.
    role: Literal["owner", "viewer"] = "viewer"

    @field_validator("name")
    @classmethod
    def plain_name(cls, value: str) -> str:
        return clean_text(value, "name")

    @field_validator("phone")
    @classmethod
    def e164(cls, value: str) -> str:
        return normalize_phone(value)


class PersonPatch(BaseModel):
    """What can be changed about a person: the name and the WhatsApp number."""

    model_config = ConfigDict(extra="forbid")
    name: StrictStr | None = Field(None, max_length=160)
    phone: StrictStr | None = Field(None, max_length=40)

    @field_validator("name")
    @classmethod
    def plain_name(cls, value: str | None) -> str | None:
        return clean_text(value, "name") if value is not None else None

    @field_validator("phone")
    @classmethod
    def e164(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None else None


class CodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: StrictStr = Field(min_length=1, max_length=12)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---- who is in the account

def _members(db: Any, tenant_id: UUID) -> dict[str, dict[str, Any]]:
    """The logged-in owners of the account with their profile, by user id."""
    ids = [m["user_id"] for m in db.table("tenant_members").select("user_id").eq("tenant_id", str(tenant_id)).execute().data]
    if not ids:
        return {}
    profiles = db.table("profiles").select("user_id,full_name,phone,phone_verified_at").in_("user_id", ids).execute().data
    return {p["user_id"]: p for p in profiles}


def _contacts(db: Any, tenant_id: UUID) -> list[dict[str, Any]]:
    rows = db.table("people").select("id,name,phone,role,verified_at,created_at").eq("tenant_id", str(tenant_id)).execute().data
    return sorted(rows, key=lambda r: r.get("created_at") or "")


def _shape_member(profile: dict[str, Any], me: UUID) -> dict[str, Any]:
    return {
        "id": profile["user_id"], "name": profile["full_name"], "phone": profile["phone"], "role": "owner",
        "verified": bool(profile.get("phone_verified_at")), "is_self": profile["user_id"] == str(me), "is_member": True,
    }


def _shape_contact(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "phone": row["phone"], "role": row["role"], "verified": bool(row.get("verified_at")), "is_self": False, "is_member": False}


def list_people(db: Any, user: CurrentUser) -> list[dict[str, Any]]:
    members = [_shape_member(p, user.id) for p in _members(db, user.tenant_id).values()]
    members.sort(key=lambda p: (not p["is_self"], p["name"].lower()))
    return members + [_shape_contact(c) for c in _contacts(db, user.tenant_id)]


def _find(db: Any, user: CurrentUser, person_id: UUID) -> dict[str, Any]:
    """A person of THIS account (another account's person looks the same as a missing one)."""
    for person in list_people(db, user):
        if person["id"] == str(person_id):
            return person
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="person not found")


def _number_taken(db: Any, user: CurrentUser, phone: str) -> bool:
    """The number is already in this account (as a member or a contact)."""
    return any(p["phone"] == phone for p in list_people(db, user))


def _verified_elsewhere(db: Any, phone: str, own_id: str) -> bool:
    """Another login or contact has already confirmed this number (one number, one person)."""
    profiles = db.table("profiles").select("user_id").eq("phone", phone).execute().data
    contacts = db.table("people").select("id").eq("phone", phone).execute().data
    taken = [p for p in profiles if p["user_id"] != own_id and _is_verified(db, "profiles", "user_id", p["user_id"])]
    taken += [c for c in contacts if c["id"] != own_id and _is_verified(db, "people", "id", c["id"])]
    return bool(taken) or taken_elsewhere(db, phone, own_id)


def _is_verified(db: Any, table: str, key: str, value: str) -> bool:
    column = "phone_verified_at" if table == "profiles" else "verified_at"
    rows = db.table(table).select(column).eq(key, value).limit(1).execute().data
    return bool(rows and rows[0].get(column))


# ---- the endpoints

@router.get("")
def read_people(user: CurrentUser = Depends(get_current_user)) -> list[dict[str, Any]]:
    return list_people(get_supabase(), user)


@router.post("", status_code=status.HTTP_201_CREATED)
def add_person(body: PersonIn, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    db = get_supabase()
    existing = list_people(db, user)
    if len(existing) >= MAX_PEOPLE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"An account can have at most {MAX_PEOPLE} people.")
    if any(p["phone"] == body.phone for p in existing):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already added.")
    if taken_elsewhere(db, body.phone):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already used by another account.")
    # A number that was typed in is taken as confirmed: there is no code step and nothing says "not verified".
    row = _insert_contact(db, {"tenant_id": str(user.tenant_id), "name": body.name, "phone": body.phone, "role": body.role, "verified_at": _now().isoformat()})
    return _shape_contact(row)


@router.delete("/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_person(person_id: UUID, user: CurrentUser = Depends(get_current_user)) -> None:
    db = get_supabase()
    person = _find(db, user, person_id)
    if person["is_member"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This person has a login. Their access is managed with the account, not here.")
    db.table("people").delete().eq("id", person["id"]).eq("tenant_id", str(user.tenant_id)).execute()
    db.table("phone_codes").delete().eq("subject", person["id"]).execute()


def _insert_contact(db: Any, row: dict[str, Any]) -> dict[str, Any]:
    try:
        return db.table("people").insert(row).execute().data[0]
    except Exception as exc:  # noqa: BLE001 - the database lets one account hold a confirmed number
        if getattr(exc, "code", None) == UNIQUE_VIOLATION:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already used by another account.") from exc
        raise


@router.patch("/{person_id}")
def change_person(person_id: UUID, body: PersonPatch, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    """Change the name or the WhatsApp number. You change your own number; a colleague with a login changes theirs."""
    db = get_supabase()
    person = _find(db, user, person_id)
    if body.name is None and body.phone is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nothing to change.")
    if person["is_member"] and not person["is_self"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only this person can change their own number.")

    changes: dict[str, Any] = {}
    if body.name is not None:
        changes["full_name" if person["is_member"] else "name"] = body.name
    if body.phone is not None and body.phone != person["phone"]:
        if any(p["phone"] == body.phone and p["id"] != person["id"] for p in list_people(db, user)):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already added.")
        if taken_elsewhere(db, body.phone, person["id"]):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already used by another account.")
        changes["phone"] = body.phone
        changes["phone_verified_at" if person["is_member"] else "verified_at"] = _now().isoformat()
    if changes:
        try:
            if person["is_member"]:
                db.table("profiles").update(changes).eq("user_id", person["id"]).execute()
            else:
                db.table("people").update(changes).eq("id", person["id"]).eq("tenant_id", str(user.tenant_id)).execute()
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "code", None) == UNIQUE_VIOLATION:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already used by another account.") from exc
            raise
        if "phone" in changes:
            # A code that was sent to the old number is no good for the new one.
            db.table("phone_codes").delete().eq("subject", person["id"]).execute()
    return _find(db, user, person_id)


def _hash_code(code: str, salt: str) -> str:
    return hash_token(f"{salt}:{code}")


@router.post("/{person_id}/phone-code")
def send_code(person_id: UUID, user: CurrentUser = Depends(get_current_user), sender: PhoneSender = Depends(get_sender)) -> dict[str, Any]:
    db = get_supabase()
    person = _find(db, user, person_id)
    if not person["phone"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="There is no WhatsApp number to confirm yet.")
    if person["verified"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already verified.")
    now = _now()

    rows = db.table("phone_codes").select("*").eq("subject", person["id"]).limit(1).execute().data
    previous = rows[0] if rows else None
    sends = 0
    window_start = now
    if previous:
        if now - _time(previous["sent_at"]) < RESEND_AFTER:
            wait = int((RESEND_AFTER - (now - _time(previous["sent_at"]))).total_seconds()) + 1
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"Wait {wait} seconds before asking for another code.", headers={"Retry-After": str(wait)})
        window_start = _time(previous["window_started_at"])
        sends = previous["sends_in_window"]
        if now - window_start >= timedelta(hours=1):
            window_start, sends = now, 0
        if sends >= MAX_CODES_PER_HOUR:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many codes were asked for this number. Try again in an hour.", headers={"Retry-After": "3600"})

    code = f"{secrets.randbelow(10**6):06d}"
    salt = secrets.token_hex(8)
    try:
        sender(person["phone"], code)
    except NotConfigured as exc:
        if not get_settings().dev_show_phone_codes:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        log.warning("DEV_SHOW_PHONE_CODES is on: the code is returned in the answer. Never use this for real people.")
    record = {
        "tenant_id": str(user.tenant_id), "subject": person["id"], "phone": person["phone"], "salt": salt, "code_hash": _hash_code(code, salt),
        "expires_at": (now + CODE_LIFETIME).isoformat(), "attempts": 0, "sent_at": now.isoformat(),
        "window_started_at": window_start.isoformat(), "sends_in_window": sends + 1,
    }
    if previous:
        db.table("phone_codes").update(record).eq("subject", person["id"]).execute()
    else:
        db.table("phone_codes").insert(record).execute()
    answer: dict[str, Any] = {"expires_in_minutes": int(CODE_LIFETIME.total_seconds() // 60)}
    if get_settings().dev_show_phone_codes:
        answer["demo_code"] = code
    return answer


@router.post("/{person_id}/phone-confirm")
def confirm_code(person_id: UUID, body: CodeIn, user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    db = get_supabase()
    person = _find(db, user, person_id)
    if person["verified"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already verified.")
    rows = db.table("phone_codes").select("*").eq("subject", person["id"]).limit(1).execute().data
    if not rows:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ask for a code first.")
    entry = rows[0]
    # The code belongs to the number it was sent to: a number changed after the code was sent cannot be verified with it.
    if entry["phone"] != person["phone"] or _now() > _time(entry["expires_at"]):
        db.table("phone_codes").delete().eq("subject", person["id"]).execute()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That code expired. Ask for a new one.")
    if entry["attempts"] >= MAX_TRIES:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many wrong tries. Ask for a new code.")
    # Counted before it is compared, so parallel guesses cannot all slip past the limit.
    db.table("phone_codes").update({"attempts": entry["attempts"] + 1}).eq("subject", person["id"]).execute()
    if not hmac.compare_digest(_hash_code(body.code.strip(), entry["salt"]), entry["code_hash"]):
        left = MAX_TRIES - entry["attempts"] - 1
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"That code is not right. {left} {'try' if left == 1 else 'tries'} left." if left > 0 else "Too many wrong tries. Ask for a new code.",
        )
    if _verified_elsewhere(db, person["phone"], person["id"]):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already verified by another account.")

    stamp = _now().isoformat()
    try:
        if person["is_member"]:
            db.table("profiles").update({"phone_verified_at": stamp}).eq("user_id", person["id"]).execute()
        else:
            db.table("people").update({"verified_at": stamp}).eq("id", person["id"]).eq("tenant_id", str(user.tenant_id)).execute()
    except Exception as exc:  # noqa: BLE001 - the database refuses a second verified owner of one number
        if getattr(exc, "code", None) == UNIQUE_VIOLATION:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This number is already verified by another account.") from exc
        raise
    db.table("phone_codes").delete().eq("subject", person["id"]).execute()
    return _find(db, user, person_id)
