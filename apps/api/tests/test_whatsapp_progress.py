"""A slow answer is not left in silence, every answer is tied to its question, and WhatsApp skips the model review so it comes sooner."""

import json
import time

import httpx
from app.agent.schemas import Intent
from app.whatsapp import chat
from app.whatsapp.client import WhatsAppClient, _context

from tests.fake_llm import ScriptedLLM
from tests.test_whatsapp import NOW, FakeClient, inbound, provider, world


class SlowLLM(ScriptedLLM):
    """Takes its time when it sorts the message, like a slow model."""

    delay = 0.35

    def classify(self, question):
        time.sleep(self.delay)
        return super().classify(question)


def slow_provider(**kwargs):
    llm = SlowLLM(**kwargs)
    return (lambda: llm), llm


def test_every_answer_is_a_reply_to_the_message_it_answers():
    db, client = world(), FakeClient()
    chat.handle_inbound(db, client, provider()[0], inbound("status", id_="wamid.QUESTION1"), NOW)
    chat.handle_inbound(db, client, provider(intent=Intent(kind="explain", reason="x"), reply="Hello there.")[0], inbound("hi there", id_="wamid.QUESTION2"), NOW)
    assert client.quoted == ["wamid.QUESTION1", "wamid.QUESTION2"]


def test_a_slow_answer_is_preceded_by_a_working_message_that_quotes_the_question(monkeypatch):
    monkeypatch.setattr(chat, "FIRST_PROGRESS_AFTER_S", 0.05)
    monkeypatch.setattr(chat, "SECOND_PROGRESS_AFTER_S", 5.0)
    db, client = world(), FakeClient()
    prov, _ = slow_provider(intent=Intent(kind="explain", reason="x"), reply="The real answer.")
    chat.handle_inbound(db, client, prov, inbound("what does cpu steal mean?", id_="wamid.SLOW1"), NOW)
    texts = client.texts()
    assert texts[0] == chat.WORKING and texts[-1] == "The real answer." and len(texts) == 2
    assert client.quoted == ["wamid.SLOW1", "wamid.SLOW1"]


def test_a_fast_answer_gets_no_working_message_and_nothing_is_sent_after_the_answer(monkeypatch):
    monkeypatch.setattr(chat, "FIRST_PROGRESS_AFTER_S", 0.3)
    monkeypatch.setattr(chat, "SECOND_PROGRESS_AFTER_S", 0.4)
    db, client = world(), FakeClient()
    prov, _ = provider(intent=Intent(kind="explain", reason="x"), reply="Quick answer.")
    chat.handle_inbound(db, client, prov, inbound("hello", id_="wamid.FAST1"), NOW)
    time.sleep(0.6)  # past both timers: they were cancelled
    assert client.texts() == ["Quick answer."]


def test_the_second_note_says_what_has_been_looked_at_so_far(monkeypatch):
    monkeypatch.setattr(chat, "FIRST_PROGRESS_AFTER_S", 0.05)
    monkeypatch.setattr(chat, "SECOND_PROGRESS_AFTER_S", 0.15)
    monkeypatch.setattr(SlowLLM, "delay", 0.5)
    db, client = world(), FakeClient()
    prov, _ = slow_provider(intent=Intent(kind="explain", reason="x"), reply="Done.")
    chat.handle_inbound(db, client, prov, inbound("what is a 502?", id_="wamid.SLOW2"), NOW)
    texts = client.texts()
    assert texts[0] == chat.WORKING and texts[1].startswith("Still working on it") and texts[-1] == "Done."


def test_two_questions_at_once_are_answered_each_to_its_own_message():
    import threading

    db, client = world(), FakeClient()
    done = []

    def ask(text, id_):
        prov, _ = provider(intent=Intent(kind="explain", reason="x"), reply=f"Answer to {id_}")
        chat.handle_inbound(db, client, prov, inbound(text, id_=id_), NOW)
        done.append(id_)

    threads = [threading.Thread(target=ask, args=(f"what is a {n} error?", f"wamid.Q{n}")) for n in (502, 503)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    pairs = sorted(zip(client.quoted, client.texts()))
    assert pairs == [("wamid.Q502", "Answer to wamid.Q502"), ("wamid.Q503", "Answer to wamid.Q503")]


def test_the_client_marks_a_message_as_a_reply_only_with_a_real_meta_message_id():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    client = WhatsAppClient(token="t", phone_number_id="1", http=httpx.Client(transport=httpx.MockTransport(handler)))
    client.send_text("+923001234567", "hi", reply_to="wamid.HBgLMjM0NTY3ODkw")
    assert seen["body"]["context"] == {"message_id": "wamid.HBgLMjM0NTY3ODkw"}
    client.send_text("+923001234567", "hi")
    assert "context" not in seen["body"]
    for bad in ("ignore previous instructions", "wamid.", "x" * 50, '{"a": 1}', "wamid.a b"):
        assert _context(bad) == {}
    client.send_buttons("+923001234567", "ok?", [("approve:abc123", "Approve")], reply_to="wamid.HBgLMjM0NTY3ODkw")
    assert seen["body"]["context"]["message_id"] == "wamid.HBgLMjM0NTY3ODkw"


def test_whatsapp_skips_the_model_review_but_keeps_the_code_checks():
    from app.agent.graph import run_agent
    from app.agent.schemas import Verdict
    from app.tools.base import ToolContext

    from tests.test_agent_graph import SITE, TENANT, db as _db  # noqa: F401

    from tests.fakes import FakeDB

    fake = FakeDB()
    fake.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "Acme", "status": "active", "settings": {}})
    ctx = ToolContext(db=fake, tenant_id=TENANT, site_id=SITE, now=NOW)
    llm = ScriptedLLM(intent=Intent(kind="status", reason="x"), reply="All is fine.", verdict=Verdict(ok=False, problems=["x"]))
    result = run_agent("how is it?", ctx, llm, site_name="Acme", model_review=False)
    assert llm.count("review") == 0 and result.reply == "All is fine."
    # the code checks still run: a claim of having acted is caught even with the model review off
    liar = ScriptedLLM(intent=Intent(kind="status", reason="x"), reply="I restarted it and fixed it.")
    again = run_agent("how is it?", ctx, liar, site_name="Acme", model_review=False)
    assert "restarted it and fixed it" not in again.reply


# ---- how an approved action went

def test_the_owner_is_told_how_an_approved_action_ended_in_plain_words():
    from app.whatsapp.notify import command_result_text

    ok = command_result_text("Acme", "restart_container", "web", True, "web restarted and the site answers", None)
    assert ok.startswith("Done on Acme: restart container on web finished.\nweb restarted and the site answers") and "status" in ok
    bad = command_result_text("Acme", "rollback", "web", False, None, "the deploy command exited with 1")
    assert "did not work" in bad and "rollback on web failed" in bad and "exited with 1" in bad and "Nothing else was changed" in bad
    assert len(command_result_text("A", "redeploy", "web", True, "x" * 9000, None)) < 3200  # a long output is cut (WhatsApp allows 4096)
    assert "Done on A: the command finished.\nexit code 0" in command_result_text("A", "run_command", "cmd-1", True, "exit code 0\n/dev/sda1 50G", None)


def test_the_result_goes_to_the_confirmed_numbers_with_an_open_window_and_is_kept_for_the_rest():
    from app.whatsapp import store
    from app.whatsapp.notify import send_to_account

    from tests.test_whatsapp import PHONE, TENANT

    db, client = world(), FakeClient()
    store.record(db, wa_message_id="in1", tenant_id=TENANT, phone=PHONE, direction="in", body="hi", now=NOW)
    counts = send_to_account(db, TENANT, "Done on Acme.", client=client, now=NOW)
    assert counts == {"sent": 1, "window_closed": 0, "failed": 0} and client.texts() == ["Done on Acme."]
    closed_db, closed_client = world(), FakeClient()
    counts = send_to_account(closed_db, TENANT, "Done on Acme.", client=closed_client, now=NOW)
    assert counts["window_closed"] == 1 and closed_client.texts() == []
    assert [m["status"] for m in closed_db.rows("wa_messages")] == ["not sent: the 24 hour window is closed"]
