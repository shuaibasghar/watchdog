from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from postgrest.exceptions import APIError
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app import audit
from app.db.client import get_supabase
from app.deps import CurrentUser, get_current_user
from app.dns_verify import DnsResult, check_txt, txt_record_name, txt_record_value
from app.hostnames import normalize_hostname
from app.policy.check import TARGET_PATTERN
from app.rules.store import resolve_collector_offline
from app.security import generate_token, generate_verification_token, hash_token

log = logging.getLogger("watchdog.sites")

router = APIRouter(prefix="/sites", tags=["sites"])

# Fixed for now; they move to per-tenant settings later.
MAX_SITES_PER_TENANT = 5
CHALLENGE_TTL = timedelta(days=7)
MIN_SECONDS_BETWEEN_ATTEMPTS = 30  # DNS needs time to propagate; this also limits lookups
MAX_ATTEMPTS_PER_CHALLENGE = 100
UNIQUE_VIOLATION = "23505"

# Sites a user may verify: new ones, and ones suspended because the record disappeared.
VERIFIABLE_STATUSES = ["pending_verification", "suspended"]


MAX_ALLOWED_TARGETS = 20


class SiteSettingsIn(BaseModel):
    """What the owner may change about what actions are allowed. Nothing else in `settings` can be set from here."""

    model_config = ConfigDict(extra="forbid")
    # A real true or false only: the text "yes" or the number 1 must not switch actions on.
    actions_enabled: StrictBool | None = None
    # A second, separate switch for redeploy and rollback (they run the owner's deploy command). Off by default.
    deploys_enabled: StrictBool | None = None
    # Let the assistant READ the website's code and configuration (read only; the collector hides secrets and refuses .env files and keys). Off by default.
    code_access: StrictBool | None = None
    # Pause the collector to save database space: its samples are not stored and no "collector offline" alarm opens.
    collector_paused: StrictBool | None = None
    allowed_targets: list[str] | None = Field(None, max_length=MAX_ALLOWED_TARGETS)

    @field_validator("allowed_targets")
    @classmethod
    def plain_names(cls, names: list[str] | None) -> list[str] | None:
        if names is None:
            return None
        for name in names:
            # The same rule the policy check uses, so a name that is saved here can never be refused as malformed later.
            if not isinstance(name, str) or not TARGET_PATTERN.fullmatch(name):
                raise ValueError(f"{name!r} is not a plain container or process name (letters, digits, _ . -)")
        return list(dict.fromkeys(names))


class AddSiteIn(BaseModel):
    hostname: str = Field(max_length=253)
    # How the site runs, so the collector and the agent know where to look. Stored in
    # sites.settings next to the allowed containers or processes.
    runtime: Literal["docker", "pm2"] = "docker"
    proxy: Literal["caddy", "nginx", "none"] = "none"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _challenge_body(site: dict, challenge: dict) -> dict:
    """What the user needs to add to their DNS."""
    return {
        "site_id": site["id"],
        "hostname": site["hostname"],
        "status": site["status"],
        "txt_record_name": txt_record_name(site["hostname"]),
        "txt_record_value": txt_record_value(challenge["token"]),
        "expires_at": challenge["expires_at"],
    }


def _own_site(site_id: UUID, user: CurrentUser) -> dict:
    """The site, only if it belongs to the user's tenant. Another tenant's site and a site
    that does not exist both give 404, so ids of other tenants cannot be probed."""
    rows = (
        get_supabase()
        .table("sites")
        .select("id, tenant_id, hostname, status")
        .eq("id", str(site_id))
        .eq("tenant_id", str(user.tenant_id))
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="site not found")
    return rows[0]


def _open_challenge(site_id: str) -> dict | None:
    rows = (
        get_supabase()
        .table("domain_verifications")
        .select("*")
        .eq("site_id", site_id)
        .is_("verified_at", "null")
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def _new_challenge(site: dict) -> dict:
    db = get_supabase()
    # An expired challenge is replaced; the unique index allows one open challenge per site.
    db.table("domain_verifications").delete().eq("site_id", site["id"]).is_("verified_at", "null").execute()
    row = {
        "tenant_id": site["tenant_id"],
        "site_id": site["id"],
        "hostname": site["hostname"],
        "token": generate_verification_token(),
        "expires_at": (_now() + CHALLENGE_TTL).isoformat(),
    }
    return db.table("domain_verifications").insert(row).execute().data[0]


@router.post("", status_code=status.HTTP_201_CREATED)
def add_site(body: AddSiteIn, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Add a hostname. The site stays pending (nothing is monitored) until the DNS TXT
    record shown in the response is published and verified."""
    try:
        hostname = normalize_hostname(body.hostname)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    db = get_supabase()
    count = db.table("sites").select("id", count="exact").eq("tenant_id", str(user.tenant_id)).execute().count
    if count is not None and count >= MAX_SITES_PER_TENANT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="site limit reached")

    try:
        site = (
            db.table("sites")
            .insert({
                "tenant_id": str(user.tenant_id),
                "name": hostname,
                "url": f"https://{hostname}",
                "hostname": hostname,
                "status": "pending_verification",
                "settings": {"runtime": body.runtime, "proxy": body.proxy},
            })
            .execute()
            .data[0]
        )
    except APIError as exc:
        if exc.code == UNIQUE_VIOLATION:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="this hostname is already in your account")
        raise

    return _challenge_body(site, _new_challenge(site))


@router.post("/{site_id}/challenge")
def get_challenge(site_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Show the TXT record to publish. Returns the current one while it is still valid,
    and issues a new one after it expired."""
    site = _own_site(site_id, user)
    if site["status"] == "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="site is already verified")

    challenge = _open_challenge(site["id"])
    if challenge is None or _parse_time(challenge["expires_at"]) <= _now():
        challenge = _new_challenge(site)
    return _challenge_body(site, challenge)


@router.post("/{site_id}/verify")
def verify_site(site_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Check the DNS TXT record. On success the site becomes active and the collector token
    is returned once; only its hash is stored, so it cannot be shown again."""
    site = _own_site(site_id, user)
    if site["status"] == "active":
        return {"site_id": site["id"], "status": "active", "verified": True}

    challenge = _open_challenge(site["id"])
    if challenge is None or _parse_time(challenge["expires_at"]) <= _now():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no valid challenge, call POST /sites/{id}/challenge first",
        )

    # Limits come first, so a script cannot turn this endpoint into a DNS lookup machine.
    if challenge["attempts"] >= MAX_ATTEMPTS_PER_CHALLENGE:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many attempts for this challenge")
    last = challenge["last_attempt_at"]
    if last is not None:
        wait = MIN_SECONDS_BETWEEN_ATTEMPTS - (_now() - _parse_time(last)).total_seconds()
        if wait > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"wait {int(wait) + 1} seconds before checking again",
                headers={"Retry-After": str(int(wait) + 1)},
            )

    db = get_supabase()
    # Counted before the lookup, so parallel requests cannot all slip past the limit.
    db.table("domain_verifications").update(
        {"attempts": challenge["attempts"] + 1, "last_attempt_at": _now().isoformat()}
    ).eq("id", challenge["id"]).execute()

    result = check_txt(site["hostname"], challenge["token"])
    if result is not DnsResult.VERIFIED:
        return {
            **_challenge_body(site, challenge),
            "verified": False,
            "reason": "txt_record_not_found" if result is DnsResult.NOT_FOUND else "dns_lookup_failed",
        }

    collector_token = generate_token()
    try:
        activated = (
            db.table("sites")
            .update({
                "status": "active",
                "verified_at": _now().isoformat(),
                "verification_method": "dns_txt",
                "collector_token_hash": hash_token(collector_token),
                # A fresh proof: the re-check starts counting from zero.
                "txt_missing_checks": 0,
                "txt_checked_at": _now().isoformat(),
            })
            .eq("id", site["id"])
            # Only if still pending/suspended: a parallel verify must not issue a second token.
            .in_("status", VERIFIABLE_STATUSES)
            .execute()
            .data
        )
    except APIError as exc:
        if exc.code == UNIQUE_VIOLATION:
            # Another tenant already holds this hostname as active.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="this hostname is already verified by another account")
        raise

    if not activated:
        return {"site_id": site["id"], "status": "active", "verified": True}

    db.table("domain_verifications").update({"verified_at": _now().isoformat()}).eq("id", challenge["id"]).execute()
    return {
        "site_id": site["id"],
        "status": "active",
        "verified": True,
        # Shown once. Put it in the collector's .env as COLLECTOR_TOKEN.
        "collector_token": collector_token,
    }


@router.post("/{site_id}/settings")
def change_settings(site_id: UUID, body: SiteSettingsIn, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Turn actions on or off for a site, and set which containers or processes an action may touch.

    Actions are off until the owner turns them on here. Every change goes to the audit log.
    """
    if body.actions_enabled is None and body.deploys_enabled is None and body.code_access is None and body.collector_paused is None and body.allowed_targets is None:
        raise HTTPException(status_code=422, detail="nothing to change")

    db = get_supabase()
    rows = (
        db.table("sites")
        .select("id,tenant_id,name,status,settings")
        .eq("id", str(site_id))
        .eq("tenant_id", str(user.tenant_id))
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="site not found")
    site = rows[0]
    if site["status"] != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verify the domain first.")

    settings = dict(site["settings"]) if isinstance(site.get("settings"), dict) else {}
    # A Docker site lists containers and a PM2 site lists processes.
    key = "processes" if settings.get("runtime") == "pm2" else "containers"
    if body.actions_enabled is not None:
        settings["actions_enabled"] = body.actions_enabled
    if body.deploys_enabled is not None:
        settings["deploys_enabled"] = body.deploys_enabled
    if body.code_access is not None:
        settings["code_access"] = body.code_access
    if body.allowed_targets is not None:
        settings[key] = body.allowed_targets
    was_paused = settings.get("collector_paused") is True
    if body.collector_paused is not None:
        settings["collector_paused"] = body.collector_paused

    db.table("sites").update({"settings": settings}).eq("id", site["id"]).eq("tenant_id", site["tenant_id"]).execute()
    if body.collector_paused is not None and body.collector_paused != was_paused:
        _after_pause_change(db, site, body.collector_paused)
    audit.write(
        db, user.tenant_id, site["id"], "settings_changed", audit.owner(user.id),
        details={
            "site": site.get("name"), "actions_enabled": settings.get("actions_enabled") is not False,
            "deploys_enabled": settings.get("deploys_enabled") is not False, "code_access": settings.get("code_access") is not False, "allowed_targets": settings.get(key, []),
            "collector_paused": settings.get("collector_paused") is True,
        },
    )
    # Each switch is ON unless the owner turned it off.
    return {
        "actions_enabled": settings.get("actions_enabled") is not False,
        "deploys_enabled": settings.get("deploys_enabled") is not False,
        "code_access": settings.get("code_access") is not False,
        "collector_paused": settings.get("collector_paused") is True,
        "allowed_targets": settings.get(key, []),
    }


def _after_pause_change(db, site: dict, paused: bool) -> None:
    """Pausing closes a "collector offline" alarm (the silence is wanted now). Resuming restarts the silence clock, so the
    alarm does not open in the minute before the first new sample arrives. A failure here must not undo the switch."""
    try:
        if paused:
            resolve_collector_offline(db, UUID(site["id"]))
        else:
            db.table("site_status").update({"updated_at": _now().isoformat()}).eq("site_id", site["id"]).eq("tenant_id", site["tenant_id"]).execute()
    except Exception:
        log.exception("could not tidy up after the collector of site %s was %s", site["id"], "paused" if paused else "resumed")


@router.post("/{site_id}/rotate-token")
def rotate_token(site_id: UUID, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Issue a new collector token. The old one stops working at once, and the new one is shown once.

    For a lost or leaked token: only the hash is stored, so a lost token cannot be shown again. The collector keeps
    failing with 401 until COLLECTOR_TOKEN in its .env is replaced and it is restarted.
    """
    site = _own_site(site_id, user)
    if site["status"] != "active":
        # A pending site has no token yet; a suspended one gets a token when it is verified again.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verify the domain first.")

    db = get_supabase()
    new_token = generate_token()
    rotated = (
        db.table("sites")
        .update({"collector_token_hash": hash_token(new_token)})
        .eq("id", site["id"])
        .eq("tenant_id", site["tenant_id"])
        # Not if the site was suspended in the meantime.
        .eq("status", "active")
        .execute()
        .data
    )
    if not rotated:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verify the domain first.")

    # The token itself is never written to the audit log.
    audit.write(db, user.tenant_id, site["id"], "token_rotated", audit.owner(user.id), details={"site": site.get("hostname")})
    return {"site_id": site["id"], "collector_token": new_token}


@router.delete("/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_site(site_id: UUID, confirm: str = Query(..., max_length=253, description="The host name of the site, typed out."), user: CurrentUser = Depends(get_current_user)) -> None:
    """Delete a site and everything stored for it (samples, incidents, logs, requests, the audit trail of the site).

    It cannot be undone, so the caller must type the host name of the site: a stray request, or one for the wrong site, does
    nothing. The collector's token stops working at once because its row is gone. Only the owner of the account can do it
    (another account's site and a missing site both give 404)."""
    site = _own_site(site_id, user)
    if confirm.strip().lower().rstrip(".") != site["hostname"].lower():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Type the host name of the site to confirm that it should be deleted.")
    get_supabase().table("sites").delete().eq("id", site["id"]).eq("tenant_id", site["tenant_id"]).execute()
    # The audit rows of the site go with it (they belong to it), so this line in the server log is the record.
    log.warning("site %s (%s) of tenant %s was removed by user %s", site["id"], site["hostname"], site["tenant_id"], user.id)
