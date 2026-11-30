"""Sign-up asks for an email and a password; the WhatsApp number at onboarding is optional while its code check is on hold."""

import uuid

import pytest
from app import onboarding, people_api
from app.deps import AuthUser, CurrentUser, get_auth_user, get_current_user
from app.main import app
from app.onboarding import OnboardingIn
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.fakes import FakeDB

USER, TENANT = uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(onboarding, "get_supabase", lambda: db)
    monkeypatch.setattr(people_api, "get_supabase", lambda: db)
    app.dependency_overrides[get_auth_user] = lambda: AuthUser(id=USER)
    yield TestClient(app), db
    app.dependency_overrides.clear()


def body(**extra):
    return {"full_name": "Ali Khan", "organization_name": "Acme", **extra}


def test_a_number_is_not_required(client):
    http, db = client
    assert http.post("/onboarding", json=body()).status_code == 201
    assert db.rows("profiles")[0]["phone"] is None


@pytest.mark.parametrize("empty", ["", "   ", None])
def test_an_empty_number_means_no_number(client, empty):
    http, db = client
    assert http.post("/onboarding", json=body(phone=empty)).status_code == 201
    assert db.rows("profiles")[0]["phone"] is None


def test_a_given_number_is_still_checked_and_cleaned(client):
    http, db = client
    assert http.post("/onboarding", json=body(phone="0300 1234567")).status_code == 422
    assert http.post("/onboarding", json=body(phone="+92 300 1234567")).status_code == 201
    assert db.rows("profiles")[0]["phone"] == "+923001234567"


def test_the_model_keeps_none_for_no_number():
    assert OnboardingIn(full_name="Ali", phone=None).phone is None
    with pytest.raises(ValidationError):
        OnboardingIn(full_name="Ali", phone="12345")


def test_a_code_cannot_be_sent_for_an_owner_with_no_number(client):
    http, db = client
    http.post("/onboarding", json=body())
    tenant = db.rows("tenant_members")[0]["tenant_id"]
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, tenant_id=uuid.UUID(tenant))
    answer = http.post(f"/people/{USER}/phone-code")
    assert answer.status_code == 422
    assert "no WhatsApp number" in answer.json()["detail"]
    assert db.rows("phone_codes") == []


def test_a_given_number_is_confirmed_at_once_and_no_number_means_nothing_to_confirm(client):
    http, db = client
    assert http.post("/onboarding", json=body(phone="+92 300 1234567")).status_code == 201
    assert db.rows("profiles")[0]["phone_verified_at"]


def test_no_number_stays_unconfirmed(client):
    http, db = client
    assert http.post("/onboarding", json=body()).status_code == 201
    assert db.rows("profiles")[0]["phone_verified_at"] is None


def test_a_number_that_another_account_holds_is_refused(client):
    http, db = client
    db.rows("profiles").append({"user_id": str(uuid.uuid4()), "full_name": "Other", "phone": "+923001234567", "phone_verified_at": "2026-11-01T00:00:00+00:00"})
    r = http.post("/onboarding", json=body(phone="+92 300 1234567"))
    assert r.status_code == 409 and "another account" in r.json()["detail"]
    assert [p for p in db.rows("profiles") if p["user_id"] == str(USER)] == []
