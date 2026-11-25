import uuid

import pytest
from app import sites as sites_module
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.security import hash_token
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
SITE, SIBLING, OTHER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    for sid, tenant, host, status in ((SITE, TENANT, "shop.example.com", "active"), (SIBLING, TENANT, "blog.example.com", "active"), (OTHER, OTHER_TENANT, "theirs.example.com", "active")):
        fake.rows("sites").append({"id": str(sid), "tenant_id": str(tenant), "hostname": host, "name": host, "status": status, "collector_token_hash": hash_token(f"wd_{host}")})
    monkeypatch.setattr(sites_module, "get_supabase", lambda: fake)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=TENANT)
    yield fake
    app.dependency_overrides.clear()


def remove(site, confirm="shop.example.com"):
    return TestClient(app).delete(f"/sites/{site}", params={"confirm": confirm} if confirm is not None else {})


def ids(db):
    return {r["id"] for r in db.rows("sites")}


def test_the_site_is_deleted_when_its_host_name_is_typed(db):
    assert remove(SITE).status_code == 204
    assert ids(db) == {str(SIBLING), str(OTHER)}


@pytest.mark.parametrize("confirm", ["SHOP.EXAMPLE.COM", " shop.example.com ", "shop.example.com."])
def test_capitals_spaces_and_a_trailing_dot_do_not_matter(db, confirm):
    assert remove(SITE, confirm).status_code == 204


@pytest.mark.parametrize("confirm", ["", "shop", "blog.example.com", "shop.example.com.evil.com", "yes", "delete", "x" * 300, "*"])
def test_anything_but_the_host_name_deletes_nothing(db, confirm):
    assert remove(SITE, confirm).status_code in (422,) and len(ids(db)) == 3


def test_without_a_confirmation_nothing_is_deleted(db):
    assert remove(SITE, None).status_code == 422 and len(ids(db)) == 3


def test_another_accounts_site_and_a_missing_one_are_404_and_nothing_is_deleted(db):
    assert remove(OTHER, "theirs.example.com").status_code == 404
    assert remove(uuid.uuid4()).status_code == 404
    assert len(ids(db)) == 3


def test_only_that_site_goes_not_the_other_sites_of_the_account(db):
    remove(SITE)
    assert str(SIBLING) in ids(db)


def test_a_pending_or_suspended_site_can_be_removed_too(db):
    db.rows("sites")[0]["status"] = "pending_verification"
    assert remove(SITE).status_code == 204


def test_the_collector_token_of_a_removed_site_no_longer_exists(db):
    remove(SITE)
    assert hash_token("wd_shop.example.com") not in [r["collector_token_hash"] for r in db.rows("sites")]


def test_a_bad_id_is_422_and_no_login_is_refused(db):
    assert TestClient(app).delete("/sites/not-a-uuid", params={"confirm": "x"}).status_code == 422
    app.dependency_overrides.clear()
    assert remove(SITE).status_code in (401, 403)


def test_the_removal_is_logged_with_who_did_it(db, caplog):
    import logging

    with caplog.at_level(logging.WARNING, logger="watchdog.sites"):
        remove(SITE)
    assert any("shop.example.com" in r.message and str(USER) in r.message for r in caplog.records)
