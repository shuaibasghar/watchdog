import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app import sites as sites_module
from app.deps import CurrentUser, get_current_user
from app.dns_verify import DnsResult
from app.main import app
from app.security import hash_token
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = str(uuid.uuid4()), str(uuid.uuid4()), uuid.uuid4()
NOW = datetime.now(timezone.utc)


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(sites_module, "get_supabase", lambda: fake)
    monkeypatch.setattr(sites_module, "check_txt", lambda hostname, token: DnsResult.VERIFIED)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=uuid.UUID(TENANT))
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(db):
    return TestClient(app)


def add(client, hostname="shop.example-shop.com", **extra):
    return client.post("/sites", json={"hostname": hostname, **extra})


def make_site(db, *, tenant=TENANT, hostname="shop.example-shop.com", status="pending_verification"):
    row = {"id": str(uuid.uuid4()), "tenant_id": tenant, "hostname": hostname, "status": status, "name": hostname}
    db.rows("sites").append(row)
    return row


def make_challenge(db, site, *, token="tok123", expires_in=timedelta(days=1), attempts=0, last_attempt=None):
    row = {
        "id": str(uuid.uuid4()), "tenant_id": site["tenant_id"], "site_id": site["id"], "hostname": site["hostname"],
        "token": token, "expires_at": (NOW + expires_in).isoformat(), "attempts": attempts,
        "last_attempt_at": last_attempt.isoformat() if last_attempt else None, "verified_at": None,
    }
    db.rows("domain_verifications").append(row)
    return row


# ---- add a site

def test_adding_a_site_creates_a_pending_site_and_returns_the_txt_record(client, db):
    response = add(client, "Shop.Example-Shop.com")
    assert response.status_code == 201
    body = response.json()
    assert body["hostname"] == "shop.example-shop.com" and body["status"] == "pending_verification"
    assert body["txt_record_name"] == "_watchdog.shop.example-shop.com"
    assert body["txt_record_value"].startswith("watchdog-verify=")
    [site] = db.rows("sites")
    assert site["tenant_id"] == TENANT and site["status"] == "pending_verification"
    # Nothing is monitored and there is no collector token until the domain is verified.
    assert "collector_token_hash" not in site


def test_runtime_and_proxy_are_saved_in_the_site_settings(client, db):
    add(client, runtime="pm2", proxy="nginx")
    assert db.rows("sites")[0]["settings"] == {"runtime": "pm2", "proxy": "nginx"}


def test_runtime_and_proxy_have_safe_defaults(client, db):
    add(client)
    assert db.rows("sites")[0]["settings"] == {"runtime": "docker", "proxy": "none"}


@pytest.mark.parametrize("extra", [{"runtime": "kubernetes"}, {"proxy": "apache"}, {"runtime": ""}, {"runtime": None}])
def test_unknown_runtime_or_proxy_is_refused(client, db, extra):
    assert add(client, **extra).status_code == 422
    assert db.rows("sites") == []


@pytest.mark.parametrize("hostname", ["localhost", "10.0.0.1", "https://x.com:8080", "demo.watchdog.test", "", "a b.com", "-bad-.com"])
def test_hostnames_that_cannot_be_monitored_are_refused(client, db, hostname):
    assert add(client, hostname).status_code == 422
    assert db.rows("sites") == []


def test_the_same_hostname_twice_in_one_account_is_a_conflict(client, db):
    assert add(client).status_code == 201
    assert add(client).status_code == 409
    assert len(db.rows("sites")) == 1


def test_the_site_limit_is_enforced(client, db):
    for i in range(sites_module.MAX_SITES_PER_TENANT):
        make_site(db, hostname=f"s{i}.example-shop.com")
    assert add(client, "one-more.example-shop.com").status_code == 403


def test_another_accounts_sites_do_not_count_towards_the_limit(client, db):
    for i in range(sites_module.MAX_SITES_PER_TENANT):
        make_site(db, tenant=OTHER_TENANT, hostname=f"s{i}.example-shop.com")
    assert add(client, "mine.example-shop.com").status_code == 201


def test_two_accounts_may_both_add_the_same_hostname_as_pending(client, db):
    make_site(db, tenant=OTHER_TENANT)
    assert add(client).status_code == 201


# ---- challenge

def test_the_open_challenge_is_returned_unchanged_while_it_is_valid(client, db):
    site = make_site(db)
    make_challenge(db, site, token="same-token")
    first = client.post(f"/sites/{site['id']}/challenge").json()
    second = client.post(f"/sites/{site['id']}/challenge").json()
    assert first["txt_record_value"] == second["txt_record_value"] == "watchdog-verify=same-token"


def test_an_expired_challenge_is_replaced(client, db):
    site = make_site(db)
    make_challenge(db, site, token="old", expires_in=timedelta(days=-1))
    body = client.post(f"/sites/{site['id']}/challenge").json()
    assert body["txt_record_value"] != "watchdog-verify=old"
    assert len([c for c in db.rows("domain_verifications") if c.get("verified_at") is None]) == 1


def test_another_accounts_site_looks_like_it_does_not_exist(client, db):
    site = make_site(db, tenant=OTHER_TENANT)
    assert client.post(f"/sites/{site['id']}/challenge").status_code == 404
    assert client.post(f"/sites/{site['id']}/verify").status_code == 404
    assert client.post(f"/sites/{uuid.uuid4()}/verify").status_code == 404


def test_a_verified_site_has_no_challenge(client, db):
    site = make_site(db, status="active")
    assert client.post(f"/sites/{site['id']}/challenge").status_code == 409


# ---- verify

def test_a_missing_txt_record_is_reported_without_activating_the_site(client, db, monkeypatch):
    monkeypatch.setattr(sites_module, "check_txt", lambda h, t: DnsResult.NOT_FOUND)
    site = make_site(db)
    make_challenge(db, site)
    body = client.post(f"/sites/{site['id']}/verify").json()
    assert body["verified"] is False and body["reason"] == "txt_record_not_found"
    assert body["txt_record_name"] == "_watchdog.shop.example-shop.com"
    assert site["status"] == "pending_verification" and "collector_token" not in body


def test_a_failed_dns_lookup_is_told_apart_from_a_missing_record(client, db, monkeypatch):
    monkeypatch.setattr(sites_module, "check_txt", lambda h, t: DnsResult.ERROR)
    site = make_site(db)
    make_challenge(db, site)
    assert client.post(f"/sites/{site['id']}/verify").json()["reason"] == "dns_lookup_failed"


def test_verifying_activates_the_site_and_shows_the_collector_token_once(client, db):
    site = make_site(db)
    challenge = make_challenge(db, site)
    body = client.post(f"/sites/{site['id']}/verify").json()

    assert body["verified"] is True and body["status"] == "active"
    token = body["collector_token"]
    assert token.startswith("wd_")
    assert site["status"] == "active" and site["verification_method"] == "dns_txt" and site["verified_at"]
    # Only the hash is stored, never the token itself.
    assert site["collector_token_hash"] == hash_token(token)
    assert token not in str(db.rows("sites"))
    assert challenge["verified_at"] is not None


def test_verifying_a_suspended_site_again_starts_the_ownership_re_check_from_zero(client, db):
    site = make_site(db)
    site.update({"status": "suspended", "txt_missing_checks": 4, "txt_checked_at": "2020-01-01T00:00:00+00:00"})
    make_challenge(db, site)
    assert client.post(f"/sites/{site['id']}/verify").json()["verified"] is True
    assert site["txt_missing_checks"] == 0 and site["txt_checked_at"] > "2020-01-02" and site["status"] == "active"


def test_verifying_again_never_shows_the_token_again(client, db):
    site = make_site(db)
    make_challenge(db, site)
    client.post(f"/sites/{site['id']}/verify")
    again = client.post(f"/sites/{site['id']}/verify").json()
    assert again["verified"] is True and "collector_token" not in again


def test_verify_without_a_valid_challenge_asks_for_one(client, db):
    site = make_site(db)
    assert client.post(f"/sites/{site['id']}/verify").status_code == 409
    make_challenge(db, site, expires_in=timedelta(days=-1))
    assert client.post(f"/sites/{site['id']}/verify").status_code == 409


def test_checks_must_be_at_least_thirty_seconds_apart(client, db):
    site = make_site(db)
    make_challenge(db, site, last_attempt=datetime.now(timezone.utc) - timedelta(seconds=5))  # not NOW: a long test run would age it past 30 s
    response = client.post(f"/sites/{site['id']}/verify")
    assert response.status_code == 429 and int(response.headers["Retry-After"]) > 0


def test_an_old_enough_attempt_does_not_block(client, db):
    site = make_site(db)
    make_challenge(db, site, last_attempt=NOW - timedelta(seconds=60))
    assert client.post(f"/sites/{site['id']}/verify").status_code == 200


def test_every_check_is_counted_and_the_total_is_capped(client, db):
    site = make_site(db)
    challenge = make_challenge(db, site)
    client.post(f"/sites/{site['id']}/verify")
    assert challenge["attempts"] == 1

    other = make_site(db, hostname="capped.example-shop.com")
    make_challenge(db, other, attempts=sites_module.MAX_ATTEMPTS_PER_CHALLENGE)
    assert client.post(f"/sites/{other['id']}/verify").status_code == 429


def test_a_hostname_another_account_already_verified_cannot_be_taken(client, db):
    make_site(db, tenant=OTHER_TENANT, status="active")
    mine = make_site(db)
    make_challenge(db, mine)
    assert client.post(f"/sites/{mine['id']}/verify").status_code == 409
    assert mine["status"] == "pending_verification"
