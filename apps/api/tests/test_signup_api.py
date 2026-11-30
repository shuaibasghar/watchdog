"""Sign-up without an email: the account is created already confirmed, with limits, and the failures are told in plain words."""

import pytest
from app import signup_api
from app.main import app
from app.signup_api import ALL_PER_HOUR, PER_CALLER_PER_HOUR, SignupLimiter
from fastapi.testclient import TestClient


class FakeAuth:
    def __init__(self, error=None):
        self.created, self.error = [], error
        self.admin = self

    def create_user(self, attributes):
        if self.error:
            raise self.error
        self.created.append(attributes)


class FakeDB:
    def __init__(self, error=None):
        self.auth = FakeAuth(error)


@pytest.fixture
def client(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(signup_api, "get_supabase", lambda: db)
    monkeypatch.setattr(signup_api, "limiter", SignupLimiter())
    return TestClient(app), db


def post(http, email="Ali@Example.com", password="correct horse"):
    return http.post("/auth/signup", json={"email": email, "password": password})


def test_the_account_is_created_already_confirmed_so_no_email_is_needed(client):
    http, db = client
    r = post(http)
    assert r.status_code == 201 and r.json() == {"created": True}
    assert db.auth.created == [{"email": "ali@example.com", "password": "correct horse", "email_confirm": True}]


@pytest.mark.parametrize(
    "email,password",
    [("", "correct horse"), ("not an email", "correct horse"), ("a@b", "correct horse"), ("a b@c.com", "correct horse"), ("x" * 300 + "@c.com", "correct horse"),
     ("ali@example.com", "short"), ("ali@example.com", "x" * 73), ("ali@example.com", "        "), ("ali@example.com", "ali@example.com")],
)
def test_a_bad_email_or_password_is_refused_and_nothing_is_created(client, email, password):
    http, db = client
    assert post(http, email, password).status_code == 422 and db.auth.created == []


def test_extra_fields_are_refused(client):
    http, db = client
    r = http.post("/auth/signup", json={"email": "ali@example.com", "password": "correct horse", "email_confirm": False, "role": "admin"})
    assert r.status_code == 422 and db.auth.created == []


def test_an_address_that_already_has_an_account_is_told_to_log_in(monkeypatch, client):
    http, db = client
    db.auth.error = Exception("A user with this email address has already been registered")
    r = post(http)
    assert r.status_code == 409 and "Log in instead" in r.json()["detail"]


def test_a_weak_password_from_the_auth_service_is_said_plainly(client):
    http, db = client
    db.auth.error = Exception("Password should be at least 6 characters")
    assert post(http).status_code == 422


def test_any_other_failure_is_a_calm_502_that_does_not_show_the_service_error(client):
    http, db = client
    db.auth.error = Exception("connection to https://xyz.supabase.co refused with key sb_secret_123")
    r = post(http)
    assert r.status_code == 502 and "sb_secret" not in r.text and "supabase" not in r.text.lower()


def test_a_caller_can_only_make_a_few_accounts_an_hour_and_the_server_a_limited_number():
    now = [0.0]
    limiter = SignupLimiter(lambda: now[0])
    assert all(limiter.allow("1.2.3.4") for _ in range(PER_CALLER_PER_HOUR)) and not limiter.allow("1.2.3.4")
    assert limiter.allow("5.6.7.8")  # another caller is not held back
    now[0] = 3601.0
    assert limiter.allow("1.2.3.4")  # an hour later it is allowed again
    busy = SignupLimiter(lambda: 0.0)
    assert all(busy.allow(f"10.0.{i // 250}.{i % 250}") for i in range(ALL_PER_HOUR)) and not busy.allow("9.9.9.9")


def test_the_limit_is_answered_with_429_and_retry_after(client):
    http, _ = client
    for _ in range(PER_CALLER_PER_HOUR):
        assert post(http).status_code == 201
    r = post(http)
    assert r.status_code == 429 and r.headers["retry-after"] == "3600"
