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
    # The owner paused the collector (to save database space): its samples are answered but not stored.
    paused: bool = False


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
        .select("id, tenant_id, settings")
        .eq("collector_token_hash", hash_token(credentials.credentials))
        # A site that is pending or suspended (domain not verified) is not accepted.
        .eq("status", "active")
        .limit(1)
        .execute()
    )
    if not result.data:
        raise unauthorized

    row = result.data[0]
    return CurrentSite(id=UUID(row["id"]), tenant_id=UUID(row["tenant_id"]), paused=is_paused(row.get("settings")))


def is_paused(settings: object) -> bool:
    """Paused only when the owner said so: a missing or odd value means the collector reports as usual."""
    return isinstance(settings, dict) and settings.get("collector_paused") is True


@dataclass(frozen=True)
class AuthUser:
    """A logged-in dashboard user. They may not have a tenant yet (before onboarding)."""

    id: UUID


@dataclass(frozen=True)
class CurrentUser:
    """A logged-in dashboard user and the tenant they act for."""

    id: UUID
    tenant_id: UUID


def get_auth_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthUser:
    """Identify the user from their Supabase Auth access token (Authorization: Bearer <jwt>).

    Supabase checks the token (signature, expiry). Use this where the user may not have a
    tenant yet, such as onboarding; everywhere else use get_current_user.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="login required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user = get_supabase().auth.get_user(credentials.credentials).user
    except Exception:
        # Invalid or expired token (an unreachable auth service also lands here).
        user = None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or expired login",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthUser(id=UUID(str(user.id)))


def get_current_user(user: AuthUser = Depends(get_auth_user)) -> CurrentUser:
    """A logged-in user together with their tenant.

    The tenant comes from tenant_members in the database, never from the request, so a user
    can only act for their own tenant. A user who has not finished onboarding gets 403.
    """
    # v1: one owner tenant per user. The oldest membership wins if there are several.
    rows = (
        get_supabase()
        .table("tenant_members")
        .select("tenant_id")
        .eq("user_id", str(user.id))
        .order("created_at")
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="this account has no tenant yet")
    return CurrentUser(id=user.id, tenant_id=UUID(rows[0]["tenant_id"]))
