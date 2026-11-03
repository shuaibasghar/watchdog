from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db.client import get_supabase
from app.security import hash_token

# auto_error=False so a missing header gives our 401 instead of FastAPI's default 403.
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentSite:
    """The site a collector request belongs to, as found in the database."""

    id: UUID
    tenant_id: UUID


def get_current_site(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentSite:
    """Identify the site from the collector token (Authorization: Bearer <token>).

    The site and tenant come from the database, never from the request body, so a collector
    cannot send data for another site or tenant.
    """
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        # Same message for a missing and a wrong token, so it reveals nothing.
        detail="invalid or missing collector token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    result = (
        get_supabase()
        .table("sites")
        .select("id, tenant_id")
        .eq("collector_token_hash", hash_token(credentials.credentials))
        .limit(1)
        .execute()
    )
    if not result.data:
        raise unauthorized

    row = result.data[0]
    return CurrentSite(id=UUID(row["id"]), tenant_id=UUID(row["tenant_id"]))
