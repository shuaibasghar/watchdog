"""An authentication problem on WhatsApp sending is recognised, said in words with the fix, and a messy .env value no longer causes one."""

import uuid

import httpx
import pytest
from app.config import get_settings
from app.deps import CurrentUser, get_current_user
from app.main import app
from app.whatsapp import api as wa_api
from app.whatsapp.client import AUTH_HELP, NOT_ALLOWED_HELP, WhatsAppClient, clean_secret, client_from_settings
from app.whatsapp.webhook import get_client
from fastapi.testclient import TestClient

from tests.fakes import FakeDB


def client_answering(status, body):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return WhatsAppClient(token="tok", phone_number_id="123", http=httpx.Client(transport=httpx.MockTransport(handler))), seen


@pytest.mark.parametrize(
    "status,code",
    [(401, 190), (400, 190), (401, None), (403, 10), (400, 102), (400, 200), (400, 299), (400, 131005)],
)
def test_a_refused_token_is_recognised_whatever_form_meta_uses(status, code):
    client, _ = client_answering(status, {"error": {"message": "Invalid OAuth access token - Cannot parse access token", "code": code}})
    result = client.send_text("+923001234567", "hi")
    assert not result.ok and result.auth_error and result.error == AUTH_HELP and "WHATSAPP_ACCESS_TOKEN" in result.error
    assert "tok" not in result.error.replace("token", "")  # the token itself is never in the message


def test_other_failures_are_not_called_authentication_problems():
    for status, code in ((400, 131026), (500, None), (400, 100)):
        result = client_answering(status, {"error": {"message": "Something else", "code": code}})[0].send_text("+923001234567", "hi")
        assert not result.ok and not result.auth_error
    closed = client_answering(400, {"error": {"code": 131047, "message": "Re-engagement"}})[0].send_text("+923001234567", "hi")
    assert closed.window_closed and not closed.auth_error


def test_a_number_missing_from_the_test_recipient_list_says_what_to_do():
    result = client_answering(400, {"error": {"code": 131030, "message": "Recipient phone number not in allowed list"}})[0].send_text("+923001234567", "hi")
    assert result.error == NOT_ALLOWED_HELP and not result.auth_error


def test_the_connection_check_sends_nothing_and_tells_good_from_bad():
    good, seen = client_answering(200, {"display_phone_number": "+1 555 0100", "verified_name": "WatchDog"})
    assert good.check().ok and seen[0].method == "GET" and seen[0].url.path.endswith("/123") and "messages" not in seen[0].url.path
    bad_token = client_answering(401, {"error": {"code": 190, "message": "expired"}})[0].check()
    assert not bad_token.ok and bad_token.auth_error
    bad_id = client_answering(400, {"error": {"code": 100, "message": "Unsupported get request"}})[0].check()
    assert not bad_id.ok and "WHATSAPP_PHONE_NUMBER_ID" in bad_id.error and not bad_id.auth_error
    assert not client_answering(200, {})[0].check().auth_error


@pytest.mark.parametrize("raw,clean", [("tok", "tok"), ("  tok\n", "tok"), ('"tok"', "tok"), ("'tok'", "tok"), (' "tok" \r\n', "tok"), ("", ""), (None, "")])
def test_a_messy_env_value_is_cleaned(raw, clean):
    assert clean_secret(raw) == clean


def test_a_token_with_quotes_and_a_line_end_is_sent_clean_and_the_settings_client_uses_it(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    client = WhatsAppClient(token='"tok123"\n', phone_number_id=" 999 ", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.send_text("+923001234567", "hi").ok
    assert seen[0].headers["authorization"] == "Bearer tok123" and "/999/messages" in str(seen[0].url)

    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_access_token", "  \n")
    assert client_from_settings(settings) is None  # only blanks: not set up


def test_the_status_shows_why_the_last_message_failed_and_the_check_endpoint_answers(monkeypatch):
    mine = uuid.uuid4()
    db = FakeDB()
    db.rows("wa_messages").append({"id": 1, "tenant_id": str(mine), "direction": "out", "phone": "+92300", "body": "hi", "message_type": "text", "status": "failed: " + AUTH_HELP, "created_at": "2026-11-20T12:00:00+00:00"})
    monkeypatch.setattr(wa_api, "get_supabase", lambda: db)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uuid.uuid4(), tenant_id=mine)
    bad, _ = client_answering(401, {"error": {"code": 190, "message": "expired"}})
    app.dependency_overrides[get_client] = lambda: bad
    try:
        http = TestClient(app)
        assert http.get("/whatsapp/status").json()["last_problem"] == AUTH_HELP
        checked = http.get("/whatsapp/check").json()
        assert checked == {"ok": False, "problem": AUTH_HELP}
        app.dependency_overrides[get_client] = lambda: None
        assert http.get("/whatsapp/check").json()["ok"] is False
        good, _ = client_answering(200, {})
        app.dependency_overrides[get_client] = lambda: good
        assert http.get("/whatsapp/check").json() == {"ok": True, "problem": None}
    finally:
        app.dependency_overrides.clear()


def test_the_verify_token_and_app_secret_are_compared_without_stray_spaces_or_quotes(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_verify_token", ' "my-verify"\n')
    monkeypatch.setattr(settings, "whatsapp_app_secret", "secret")
    monkeypatch.setattr(settings, "whatsapp_access_token", "tok")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1")
    answer = TestClient(app).get("/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "my-verify", "hub.challenge": "777"})
    assert answer.status_code == 200 and answer.text == "777"
