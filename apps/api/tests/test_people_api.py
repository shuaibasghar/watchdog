"""The people of an account and the proof of a WhatsApp number."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app import people_api
from app.config import get_settings
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.people_api import MAX_CODES_PER_HOUR, MAX_PEOPLE, MAX_TRIES, NotConfigured
from fastapi.testclient import TestClient

from tests.fakes import FakeDB

TENANT, OTHER_TENANT = uuid.uuid4(), uuid.uuid4()
ME, COLLEAGUE, THEIRS = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
PHONE = "+923001234567"


class Sender:
    """A stand-in for WhatsApp: remembers what it was asked to send."""

    def __init__(self, error=None):
        self.sent, self.error = [], error

    def __call__(self, phone, code):
        if self.error:
            raise self.error
        self.sent.append((phone, code))


@pytest.fixture
def world(monkeypatch):
    db = FakeDB()
    for tenant, uid, name, phone, verified in ((TENANT, ME, "Ali Khan", "+923001111111", True), (TENANT, COLLEAGUE, "Sara Co-owner", "+923002222222", False), (OTHER_TENANT, THEIRS, "Other Owner", "+923003333333", True)):
        db.rows("tenant_members").append({"tenant_id": str(tenant), "user_id": str(uid), "role": "owner"})
        db.rows("profiles").append({"user_id": str(uid), "full_name": name, "phone": phone, "phone_verified_at": "2026-11-01T00:00:00+00:00" if verified else None})
    sender = Sender()
    monkeypatch.setattr(people_api, "get_supabase", lambda: db)
    monkeypatch.setattr(get_settings(), "dev_show_phone_codes", False)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=ME, tenant_id=TENANT)
    app.dependency_overrides[people_api.get_sender] = lambda: sender
    global CURRENT_DB
    CURRENT_DB = db
    yield TestClient(app), db, sender
    app.dependency_overrides.clear()


CURRENT_DB = None


def add(client, name="Bilal", phone="+92 300 7654321", role="viewer", confirmed=False):
    """Add a contact. A new contact is confirmed at once now; the code-flow tests below need one that is not, so by default the
    confirmation is taken back (what an older, not yet confirmed contact looks like)."""
    r = client.post("/people", json={"name": name, "phone": phone, "role": role})
    if r.status_code == 201 and not confirmed:
        for row in CURRENT_DB.rows("people"):
            if row["id"] == r.json()["id"]:
                row["verified_at"] = None
        r_body = dict(r.json(), verified=False)
        r.json = lambda body=r_body: body  # type: ignore[method-assign]
    return r


# ---- who is listed

def test_the_list_has_the_logged_in_owners_first_with_themselves_on_top_then_the_contacts(world):
    client, db, _ = world
    add(client)
    people = client.get("/people").json()
    assert [(p["name"], p["is_self"], p["is_member"], p["role"], p["verified"]) for p in people] == [
        ("Ali Khan", True, True, "owner", True), ("Sara Co-owner", False, True, "owner", False), ("Bilal", False, False, "viewer", False),
    ]


def test_another_accounts_people_are_never_listed_or_reachable(world):
    client, db, sender = world
    assert "Other Owner" not in str(client.get("/people").json())
    other = db.rows("people")
    db.rows("people").append({"id": str(uuid.uuid4()), "tenant_id": str(OTHER_TENANT), "name": "Theirs", "phone": "+923009999999", "role": "viewer", "verified_at": None})
    theirs = db.rows("people")[-1]["id"]
    assert client.delete(f"/people/{theirs}").status_code == 404
    assert client.patch(f"/people/{theirs}", json={"phone": "+923008888888"}).status_code == 404
    assert client.post(f"/people/{theirs}/phone-code").status_code == 404
    assert client.post(f"/people/{theirs}/phone-confirm", json={"code": "123456"}).status_code == 404
    assert client.delete(f"/people/{THEIRS}").status_code == 404 and sender.sent == [] and other


# ---- adding

def test_a_name_with_a_line_break_is_made_one_line_not_stored_as_it_is(world):
    client, db, _ = world
    assert add(client, name="Bil\nal\tAhmed").json()["name"] == "Bil al Ahmed"


def test_a_contact_is_added_with_a_cleaned_number_and_is_confirmed_at_once(world):
    client, db, _ = world
    r = client.post("/people", json={"name": "  Bilal   Ahmed ", "phone": "0092 (300) 765-4321"})
    assert r.status_code == 201
    body = r.json()
    # No code step: a number that was typed in counts as confirmed, and nobody picks a role any more.
    assert (body["name"], body["phone"], body["verified"], body["is_member"]) == ("Bilal Ahmed", "+923007654321", True, False)
    assert db.rows("people")[0]["tenant_id"] == str(TENANT) and db.rows("people")[0]["verified_at"]


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "phone": PHONE, "role": "viewer"}, {"name": "x" * 200, "phone": PHONE, "role": "viewer"},        {"name": "Bilal", "phone": "03001234567", "role": "viewer"}, {"name": "Bilal", "phone": "+0123456789", "role": "viewer"}, {"name": "Bilal", "phone": "call me", "role": "viewer"},
        {"name": "Bilal", "phone": PHONE, "role": "admin"}, {"name": "Bilal", "phone": PHONE, "role": "OWNER"},
        {"name": "Bilal", "phone": PHONE, "role": "viewer", "verified": True}, {"name": "Bilal", "phone": PHONE, "role": "viewer", "tenant_id": str(OTHER_TENANT)},
        {"name": 5, "phone": PHONE, "role": "viewer"}, {"name": "Bilal", "phone": 923001234567, "role": "viewer"},
    ],
)
def test_a_bad_name_number_or_role_and_any_extra_field_are_refused(world, body):
    client, db, _ = world
    assert client.post("/people", json=body).status_code == 422 and db.rows("people") == []


def test_a_number_that_is_already_in_the_account_cannot_be_added_again_as_a_contact_or_as_an_owner_login(world):
    client, db, _ = world
    assert add(client, phone=PHONE).status_code == 201
    assert add(client, name="Again", phone="+92 300 1234567").status_code == 409
    assert add(client, name="Same as me", phone="+923001111111").status_code == 409
    assert len(db.rows("people")) == 1


def test_a_number_that_another_account_holds_cannot_be_added(world):
    client, db, _ = world
    r = client.post("/people", json={"name": "Bilal", "phone": "+923003333333"})  # another account's owner number
    assert r.status_code == 409 and "another account" in r.json()["detail"] and db.rows("people") == []


def test_an_account_has_a_limit_on_how_many_people(world):
    client, db, _ = world
    for i in range(MAX_PEOPLE - 2):  # two logins are there already
        assert add(client, name=f"P{i}", phone=f"+9230055{i:05d}").status_code == 201
    r = add(client, name="One too many", phone="+923009990000")
    assert r.status_code == 403 and len(db.rows("people")) == MAX_PEOPLE - 2


# ---- removing and changing a role

def test_a_contact_can_be_removed_and_its_pending_code_goes_with_it(world):
    client, db, _ = world
    pid = add(client).json()["id"]
    client.post(f"/people/{pid}/phone-code")
    assert client.delete(f"/people/{pid}").status_code == 204
    assert db.rows("people") == [] and db.rows("phone_codes") == []


def test_a_person_with_a_login_cannot_be_removed_here(world):
    client, _, _ = world
    for pid in (ME, COLLEAGUE):
        assert client.delete(f"/people/{pid}").status_code == 409


# ---- changing a number

def test_a_contacts_number_and_name_can_be_changed_and_the_new_number_is_confirmed(world):
    client, db, _ = world
    pid = client.post("/people", json={"name": "Bilal", "phone": "+923007654321"}).json()["id"]
    r = client.patch(f"/people/{pid}", json={"phone": "0092 301 1111111", "name": " Bilal  Ahmed "})
    assert r.status_code == 200
    body = r.json()
    assert (body["name"], body["phone"], body["verified"]) == ("Bilal Ahmed", "+923011111111", True)
    assert db.rows("people")[0]["phone"] == "+923011111111"


def test_changing_a_number_drops_a_code_that_was_sent_to_the_old_one(world):
    client, db, _ = world
    pid = add(client).json()["id"]
    assert client.post(f"/people/{pid}/phone-code").status_code == 200 and db.rows("phone_codes")
    assert client.patch(f"/people/{pid}", json={"phone": "+923011111111"}).status_code == 200
    assert db.rows("phone_codes") == []


def test_you_can_change_your_own_number_but_not_a_colleagues(world):
    client, db, _ = world
    r = client.patch(f"/people/{ME}", json={"phone": "+923019999999"})
    assert r.status_code == 200 and r.json()["phone"] == "+923019999999" and r.json()["verified"] is True
    assert [p for p in db.rows("profiles") if p["user_id"] == str(ME)][0]["phone"] == "+923019999999"
    assert client.patch(f"/people/{COLLEAGUE}", json={"phone": "+923018888888"}).status_code == 409


def test_a_number_in_the_account_or_in_another_account_cannot_be_taken(world):
    client, db, _ = world
    pid = client.post("/people", json={"name": "Bilal", "phone": "+923007654321"}).json()["id"]
    assert client.patch(f"/people/{pid}", json={"phone": "+923001111111"}).status_code == 409  # my own number
    assert client.patch(f"/people/{pid}", json={"phone": "+923003333333"}).status_code == 409  # another account's owner
    assert db.rows("people")[0]["phone"] == "+923007654321"


def test_a_change_needs_something_to_change_and_refuses_unknown_fields_and_bad_numbers(world):
    client, _, _ = world
    pid = client.post("/people", json={"name": "Bilal", "phone": "+923007654321"}).json()["id"]
    for body in ({}, {"role": "owner"}, {"phone": "call me"}, {"phone": "+923007654321", "verified": False}, {"name": ""}):
        assert client.patch(f"/people/{pid}", json=body).status_code == 422, body


def test_a_missing_person_and_a_bad_id_are_404_and_422(world):
    client, _, _ = world
    assert client.delete(f"/people/{uuid.uuid4()}").status_code == 404
    assert client.delete("/people/not-a-uuid").status_code == 422


def test_no_login_no_people():
    app.dependency_overrides.clear()
    client = TestClient(app)
    assert client.get("/people").status_code in (401, 403) and client.post("/people", json={}).status_code in (401, 403)


# ---- the code

def ask(client, pid):
    return client.post(f"/people/{pid}/phone-code")


def code_of(sender):
    return sender.sent[-1][1]


def test_a_code_is_sent_to_the_number_of_that_person_and_never_returned_by_the_api(world):
    client, db, sender = world
    pid = add(client).json()["id"]
    r = ask(client, pid)
    assert r.status_code == 200 and r.json() == {"expires_in_minutes": 10}
    assert len(sender.sent) == 1 and sender.sent[0][0] == "+923007654321" and len(code_of(sender)) == 6 and code_of(sender).isdigit()
    stored = db.rows("phone_codes")[0]
    assert code_of(sender) not in str(stored) and stored["code_hash"] != code_of(sender)


def test_the_logged_in_owner_verifies_their_own_number_from_their_profile(world):
    client, db, sender = world
    assert ask(client, COLLEAGUE).status_code == 200 and sender.sent[0][0] == "+923002222222"
    assert client.post(f"/people/{COLLEAGUE}/phone-confirm", json={"code": code_of(sender)}).status_code == 200
    assert next(p for p in db.rows("profiles") if p["user_id"] == str(COLLEAGUE))["phone_verified_at"]


def test_the_right_code_verifies_the_contact_and_uses_the_code_up(world):
    client, db, sender = world
    pid = add(client, role="owner").json()["id"]
    ask(client, pid)
    r = client.post(f"/people/{pid}/phone-confirm", json={"code": f" {code_of(sender)} "})
    assert r.status_code == 200 and r.json()["verified"] is True and db.rows("people")[0].get("verified_at") and db.rows("phone_codes") == []
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)}).status_code == 409


def test_a_wrong_code_counts_a_try_and_says_how_many_are_left_then_stops(world):
    client, db, sender = world
    pid = add(client).json()["id"]
    ask(client, pid)
    wrong = "000000" if code_of(sender) != "000000" else "111111"
    left = []
    for _ in range(MAX_TRIES):
        r = client.post(f"/people/{pid}/phone-confirm", json={"code": wrong})
        left.append((r.status_code, r.json()["detail"]))
    assert left[0] == (422, "That code is not right. 4 tries left.") and left[3] == (422, "That code is not right. 1 try left.") and left[4][1] == "Too many wrong tries. Ask for a new code."
    # After that even the right code is refused until a new one is asked for.
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)}).status_code == 429
    assert db.rows("people")[0].get("verified_at") is None


def test_a_new_code_resets_the_tries_and_the_old_code_stops_working(world, monkeypatch):
    client, db, sender = world
    pid = add(client).json()["id"]
    ask(client, pid)
    old = code_of(sender)
    db.rows("phone_codes")[0]["sent_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    for _ in range(3):
        client.post(f"/people/{pid}/phone-confirm", json={"code": "999999" if old != "999999" else "888888"})
    assert ask(client, pid).status_code == 200
    assert db.rows("phone_codes")[0]["attempts"] == 0
    if code_of(sender) != old:
        assert client.post(f"/people/{pid}/phone-confirm", json={"code": old}).status_code == 422
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)}).status_code == 200


def test_a_code_expires_after_ten_minutes(world):
    client, db, sender = world
    pid = add(client).json()["id"]
    ask(client, pid)
    db.rows("phone_codes")[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    r = client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)})
    assert r.status_code == 409 and "expired" in r.json()["detail"] and db.rows("phone_codes") == []


def test_confirming_without_asking_for_a_code_first_is_refused(world):
    client, _, _ = world
    pid = add(client).json()["id"]
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": "123456"}).status_code == 409


@pytest.mark.parametrize("body", [{}, {"code": ""}, {"code": 123456}, {"code": "x" * 13}, {"code": "123456", "number": "+1"}, []])
def test_a_confirmation_without_a_proper_code_is_422(world, body):
    client, _, _ = world
    pid = add(client).json()["id"]
    ask(client, pid)
    assert client.post(f"/people/{pid}/phone-confirm", json=body).status_code == 422


def test_a_code_cannot_be_asked_for_again_within_a_minute_and_not_more_than_five_an_hour(world):
    client, db, sender = world
    pid = add(client).json()["id"]
    assert ask(client, pid).status_code == 200
    r = ask(client, pid)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and len(sender.sent) == 1
    for i in range(MAX_CODES_PER_HOUR - 1):
        db.rows("phone_codes")[0]["sent_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        assert ask(client, pid).status_code == 200, i
    db.rows("phone_codes")[0]["sent_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    r = ask(client, pid)
    assert r.status_code == 429 and "hour" in r.json()["detail"] and len(sender.sent) == MAX_CODES_PER_HOUR
    db.rows("phone_codes")[0]["window_started_at"] = (datetime.now(timezone.utc) - timedelta(hours=1, minutes=1)).isoformat()
    assert ask(client, pid).status_code == 200


def test_a_number_that_is_already_verified_gets_no_code(world):
    client, _, sender = world
    assert ask(client, ME).status_code == 409 and sender.sent == []


def test_a_number_verified_by_another_account_cannot_be_verified_again(world):
    client, db, sender = world
    # Adding it is refused now; a contact that already had the number from before the rule is put in directly.
    assert add(client, phone="+923003333333").status_code == 409
    pid = str(uuid.uuid4())
    db.rows("people").append({"id": pid, "tenant_id": str(TENANT), "name": "Bilal", "phone": "+923003333333", "role": "viewer", "verified_at": None, "created_at": "2026-11-01T00:00:00+00:00"})
    ask(client, pid)
    r = client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)})
    assert r.status_code == 409 and "another account" in r.json()["detail"]
    assert db.rows("people")[0].get("verified_at") is None


def test_the_code_is_only_good_for_the_number_it_was_sent_to(world):
    client, db, sender = world
    pid = add(client).json()["id"]
    ask(client, pid)
    db.rows("people")[0]["phone"] = "+923005555555"  # the number was changed after the code went out
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": code_of(sender)}).status_code == 409


# ---- when WhatsApp is not there

def test_without_whatsapp_a_code_cannot_be_sent_and_nothing_is_stored(world):
    client, db, sender = world
    sender.error = NotConfigured("WhatsApp is not set up on this server yet, so a code cannot be sent.")
    pid = add(client).json()["id"]
    r = ask(client, pid)
    assert r.status_code == 503 and "not set up" in r.json()["detail"] and db.rows("phone_codes") == []


def test_the_real_default_sender_says_it_is_not_set_up(world):
    client, db, _ = world
    app.dependency_overrides.pop(people_api.get_sender)
    pid = add(client).json()["id"]
    assert ask(client, pid).status_code == 503


def test_for_development_the_code_can_be_shown_in_the_answer_only_when_the_flag_is_on(world, monkeypatch):
    client, db, sender = world
    sender.error = NotConfigured("not set up")
    pid = add(client).json()["id"]
    monkeypatch.setattr(get_settings(), "dev_show_phone_codes", True)
    r = ask(client, pid)
    assert r.status_code == 200 and len(r.json()["demo_code"]) == 6
    assert client.post(f"/people/{pid}/phone-confirm", json={"code": r.json()["demo_code"]}).json()["verified"] is True


def test_the_flag_is_off_by_default_and_a_working_sender_never_shows_the_code(world, monkeypatch):
    client, _, sender = world
    pid = add(client).json()["id"]
    assert "demo_code" not in ask(client, pid).json()
    assert type(get_settings()).model_fields["dev_show_phone_codes"].default is False


def test_the_migration_has_both_tables_with_row_level_security_and_the_phone_uniqueness():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0034_people_and_phone_codes.sql").read_text(encoding="utf-8")
    assert "create table public.people" in sql and "create table public.phone_codes" in sql
    assert "alter table public.people enable row level security" in sql and "alter table public.phone_codes enable row level security" in sql
    assert "people_verified_phone_key" in sql and "where verified_at is not null" in sql
    assert sql.count("create policy") == 1  # the codes table has none on purpose
