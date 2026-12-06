"""POST /account/clear-data: frees database space. The login, the account and (at the first level) the sites stay."""

import uuid

import pytest
from app import data_cleanup as cleanup_module
from app.data_cleanup import DATA_TABLES
from app.deps import CurrentUser, get_current_user
from app.main import app
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
KEPT = ("tenants", "tenant_members", "profiles", "people")


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    for tenant in (TENANT, OTHER_TENANT):
        t = str(tenant)
        fake.rows("tenants").append({"id": t, "ai_settings": {"provider": "openai"}})
        fake.rows("tenant_members").append({"tenant_id": t, "user_id": str(uuid.uuid4())})
        fake.rows("profiles").append({"tenant_id": t, "name": "Owner"})
        fake.rows("people").append({"tenant_id": t, "phone": "+920000000000"})
        fake.rows("sites").append({"id": str(uuid.uuid4()), "tenant_id": t, "status": "active", "settings": {"collector_paused": True}, "environment": {"os": "linux"}})
        fake.rows("domain_verifications").append({"tenant_id": t})
        for table in DATA_TABLES:
            fake.rows(table).extend({"tenant_id": t, "n": n} for n in range(3))
    monkeypatch.setattr(cleanup_module, "get_supabase", lambda: fake)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(db):
    return TestClient(app)


def mine(db, table, tenant=TENANT):
    return [r for r in db.rows(table) if r.get("tenant_id") == str(tenant) or r.get("id") == str(tenant)]


def test_clearing_the_data_keeps_the_login_the_sites_and_the_settings(client, db):
    r = client.post("/account/clear-data", json={"confirm": "clear"})
    assert r.status_code == 200
    body = r.json()
    assert body["failed"] == [] and body["total"] == 3 * len(DATA_TABLES) and body["deleted"]["metrics"] == 3
    for table in DATA_TABLES:
        assert mine(db, table) == [] and len(mine(db, table, OTHER_TENANT)) == 3
    for table in KEPT + ("sites", "domain_verifications"):
        assert len(mine(db, table)) == 1
    [site] = mine(db, "sites")
    assert site["settings"] == {"collector_paused": True} and site["environment"] is None


def test_the_second_level_also_deletes_the_sites_but_never_the_login(client, db):
    r = client.post("/account/clear-data", json={"level": "everything", "confirm": "DELETE EVERYTHING"})
    assert r.status_code == 200 and r.json()["deleted"]["sites"] == 1
    assert mine(db, "sites") == [] and mine(db, "domain_verifications") == []
    for table in KEPT:
        assert len(mine(db, table)) == 1
    assert len(mine(db, "sites", OTHER_TENANT)) == 1


@pytest.mark.parametrize("body", [{"confirm": ""}, {"confirm": "yes"}, {"level": "everything", "confirm": "CLEAR"}, {"confirm": "CLEAR", "tenant_id": str(OTHER_TENANT)}])
def test_nothing_is_deleted_without_the_exact_confirmation(client, db, body):
    assert client.post("/account/clear-data", json=body).status_code == 422
    assert len(mine(db, "metrics")) == 3 and len(mine(db, "sites")) == 1


def test_one_table_that_fails_does_not_stop_the_others(client, db):
    original = db.table

    def table(name):
        if name == "metrics":
            raise RuntimeError("statement timeout")
        return original(name)

    db.table = table
    body = client.post("/account/clear-data", json={"confirm": "CLEAR"}).json()
    assert body["failed"] == ["metrics"] and mine(db, "incidents") == []
