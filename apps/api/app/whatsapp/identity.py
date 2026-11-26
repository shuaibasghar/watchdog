"""Who is writing: the number of an incoming message, matched to an owner (a login) or to a contact of an account.

WhatsApp itself tells the server whose number a message came from (the webhook is signed), so a message from a number proves the
sender holds it. That is why an unconfirmed number can be confirmed by writing VERIFY from it, no code needed. Until a number is
confirmed nothing else is done for it: no questions, no approvals.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class Sender:
    kind: str  # "owner" (has a login) or "contact" (gets alerts, cannot ask or approve)
    tenant_id: UUID
    user_id: UUID | None  # owners only
    person_id: str | None  # contacts only
    name: str
    phone: str
    verified: bool


def find_sender(db: Any, phone: str) -> Sender | None:
    """The owner or contact with this number. A confirmed number wins over an unconfirmed one typed by someone else."""
    candidates: list[Sender] = []
    for profile in db.table("profiles").select("user_id,full_name,phone,phone_verified_at").eq("phone", phone).execute().data:
        member = db.table("tenant_members").select("tenant_id").eq("user_id", profile["user_id"]).limit(1).execute().data
        if member:
            candidates.append(Sender("owner", UUID(member[0]["tenant_id"]), UUID(profile["user_id"]), None, profile["full_name"], phone, bool(profile.get("phone_verified_at"))))
    for person in db.table("people").select("id,tenant_id,name,phone,verified_at").eq("phone", phone).execute().data:
        candidates.append(Sender("contact", UUID(person["tenant_id"]), None, person["id"], person["name"], phone, bool(person.get("verified_at"))))
    if not candidates:
        return None
    # Verified first, owners before contacts.
    candidates.sort(key=lambda s: (not s.verified, s.kind != "owner"))
    return candidates[0]


def verified_elsewhere(db: Any, sender: Sender) -> bool:
    """Another account already confirmed this number (a number can be confirmed by one account only)."""
    for profile in db.table("profiles").select("user_id,phone_verified_at").eq("phone", sender.phone).execute().data:
        if profile.get("phone_verified_at") and profile["user_id"] != str(sender.user_id):
            return True
    for person in db.table("people").select("id,verified_at").eq("phone", sender.phone).execute().data:
        if person.get("verified_at") and person["id"] != sender.person_id:
            return True
    return False


def confirm(db: Any, sender: Sender, now: datetime | None = None) -> None:
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    if sender.kind == "owner":
        db.table("profiles").update({"phone_verified_at": stamp}).eq("user_id", str(sender.user_id)).execute()
    else:
        db.table("people").update({"verified_at": stamp}).eq("id", sender.person_id).execute()


def recipients(db: Any, tenant_id: UUID) -> list[Sender]:
    """The confirmed numbers of an account that alerts go to: its owners and its contacts."""
    found: list[Sender] = []
    for member in db.table("tenant_members").select("user_id").eq("tenant_id", str(tenant_id)).execute().data:
        for profile in db.table("profiles").select("user_id,full_name,phone,phone_verified_at").eq("user_id", member["user_id"]).execute().data:
            if profile.get("phone") and profile.get("phone_verified_at"):
                found.append(Sender("owner", tenant_id, UUID(profile["user_id"]), None, profile["full_name"], profile["phone"], True))
    for person in db.table("people").select("id,name,phone,verified_at").eq("tenant_id", str(tenant_id)).execute().data:
        if person.get("phone") and person.get("verified_at"):
            found.append(Sender("contact", tenant_id, None, person["id"], person["name"], person["phone"], True))
    return found
