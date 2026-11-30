"""One WhatsApp number belongs to one account: the check shared by sign-up and the people screen."""

from typing import Any


def taken_elsewhere(db: Any, phone: str, own_id: str | None = None) -> bool:
    """Another login or another account's contact already holds this number as confirmed (`own_id` is the person asking)."""
    for row in db.table("profiles").select("user_id,phone_verified_at").eq("phone", phone).execute().data:
        if row["user_id"] != own_id and row.get("phone_verified_at"):
            return True
    for row in db.table("people").select("id,verified_at").eq("phone", phone).execute().data:
        if row["id"] != own_id and row.get("verified_at"):
            return True
    return False
