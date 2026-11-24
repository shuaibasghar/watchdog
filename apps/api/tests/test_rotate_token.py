import uuid

import pytest
from app import sites as sites_module
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.security import hash_token
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
SITE, OTHER_SITE, PENDING = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
OLD = "wd_old-token"


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    for sid, tenant, status, h in (
        (SITE, TENANT, "active", hash_token(OLD)), (OTHER_SITE, OTHER_TENANT, "active", hash_token("wd_theirs")), (PENDING, TENANT, "pending_verification", None),
    ):
        fake.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "hostname": "acme.example", "name": "Acme", "status": status, "collector_token_hash": h, "settings": {}})
    monkeypatch.setattr(sites_module, "get_supabase", lambda: fake)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


def row(db, site):
    return next(s for s in db.rows("sites") if s["id"] == str(site))


def test_a_new_token_is_shown_once_and_replaces_the_old_one(db):
    r = TestClient(app).post(f"/sites/{SITE}/rotate-token")
    assert r.status_code == 200
    new = r.json()["collector_token"]
    assert new.startswith("wd_") and new != OLD
    assert row(db, SITE)["collector_token_hash"] == hash_token(new) != hash_token(OLD)
    assert new not in str(db.rows("sites"))  # only the hash is stored


def test_every_rotation_gives_a_different_token(db):
    c = TestClient(app)
    a, b = (c.post(f"/sites/{SITE}/rotate-token").json()["collector_token"] for _ in range(2))
    assert a != b and row(db, SITE)["collector_token_hash"] == hash_token(b)


def test_the_old_token_stops_authenticating_and_the_new_one_works(db, monkeypatch):
    from app import deps
    from fastapi.security import HTTPAuthorizationCredentials

    monkeypatch.setattr(deps, "get_supabase", lambda: db)
    new = TestClient(app).post(f"/sites/{SITE}/rotate-token").json()["collector_token"]
    ok = deps.get_current_site(HTTPAuthorizationCredentials(scheme="Bearer", credentials=new))
    assert ok.id == SITE
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        deps.get_current_site(HTTPAuthorizationCredentials(scheme="Bearer", credentials=OLD))
    assert e.value.status_code == 401


def test_another_tenants_site_and_a_missing_site_are_404_and_untouched(db):
    c = TestClient(app)
    assert c.post(f"/sites/{OTHER_SITE}/rotate-token").status_code == 404
    assert c.post(f"/sites/{uuid.uuid4()}/rotate-token").status_code == 404
    assert row(db, OTHER_SITE)["collector_token_hash"] == hash_token("wd_theirs")


def test_a_site_that_is_not_verified_has_nothing_to_rotate(db):
    assert TestClient(app).post(f"/sites/{PENDING}/rotate-token").status_code == 409
    assert row(db, PENDING)["collector_token_hash"] is None
    row(db, SITE)["status"] = "suspended"
    assert TestClient(app).post(f"/sites/{SITE}/rotate-token").status_code == 409
    assert row(db, SITE)["collector_token_hash"] == hash_token(OLD)


def test_rotation_is_audited_without_the_token(db):
    new = TestClient(app).post(f"/sites/{SITE}/rotate-token").json()["collector_token"]
    [entry] = [r for r in db.rows("audit_log") if r["event"] == "token_rotated"]
    assert entry["actor"] == f"owner:{USER}" and entry["site_id"] == str(SITE) and entry["tenant_id"] == str(TENANT)
    assert new not in str(entry) and hash_token(new) not in str(entry)


def test_a_bad_site_id_is_422(db):
    assert TestClient(app).post("/sites/not-a-uuid/rotate-token").status_code == 422


def test_it_needs_a_login():
    app.dependency_overrides.clear()
    assert TestClient(app).post(f"/sites/{SITE}/rotate-token").status_code in (401, 403)
