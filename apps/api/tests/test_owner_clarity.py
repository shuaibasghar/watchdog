"""The owner is always told exactly what is being asked: the action, the target, what it would run. And WatchDog never offers to install updates."""

import pytest
from app.action_text import request_line, runs
from app.agent.critic import check_reply
from app.agent.graph import is_update_talk, with_request_line
from app.agent.propose import Proposal

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.test_agent_graph import ask, ctx, db, down_site  # noqa: F401 - fixtures and helpers

CID = "1f2e3d4c-5b6a-7980-a1b2-c3d4e5f60718"


@pytest.mark.parametrize(
    "action,target,words",
    [
        ("restart_container", "staging-nginx-1", "docker restart staging-nginx-1"),
        ("restart_pm2_process", "api", "pm2 restart api"),
        ("redeploy", "web", "redeploy command that you wrote"),
        ("rollback", "web", "rollback command"),
        ("stop_container", "shop-backend-1", "docker stop shop-backend-1` and the container stops and STAYS stopped".replace("` and the", "`: the")),
        ("start_container", "web", "docker start web"),
        ("stop_pm2_process", "api", "pm2 stop api"),
        ("start_pm2_process", "api", "pm2 start api"),
    ],
)
def test_each_action_says_exactly_what_it_would_run(action, target, words):
    assert words in runs(action, target)
    line = request_line(action, target, CID)
    assert "Request 1f2e3d" in line and "If you approve" in line and "Nothing runs unless you approve" in line and "approve 1f2e3d" in line and "reject 1f2e3d" in line


def test_a_command_and_a_file_change_are_shown_word_for_word():
    assert "`sudo systemctl reload nginx`" in runs("run_command", "cmd-1", {"command": "sudo systemctl reload nginx"}) and "root" in runs("run_command", "cmd-1", {"command": "x"})
    change = runs("write_file", "file-1", {"path": "/srv/app/a.py", "old": "x = 1", "new": "x = 2"})
    assert "/srv/app/a.py" in change and "`x = 1`" in change and "`x = 2`" in change and ".watchdog-bak" in change
    assert "Change the file /srv/app/a.py" in request_line("write_file", "file-1", CID, params={"path": "/srv/app/a.py", "content": "y"})


def test_the_request_is_stated_by_code_after_the_answer_whatever_the_model_wrote():
    wrong = "The services are down. Should I run the request to install updates, since it may fix this?"
    text = with_request_line(wrong, Proposal(CID, "restart_container", "staging-nginx-1", 10))
    assert text.startswith("The services are down.") and text.rstrip().endswith("reject 1f2e3d")
    assert "Restart the container staging-nginx-1" in text and "`docker restart staging-nginx-1`" in text
    assert with_request_line("No request here.", None) == "No request here."


def test_a_long_answer_is_cut_so_the_request_line_is_never_lost():
    from app.agent.graph import MAX_REPLY_LENGTH

    text = with_request_line("x " * 4000, Proposal(CID, "rollback", "web", 10))
    assert len(text) <= MAX_REPLY_LENGTH and "Request 1f2e3d" in text


@pytest.mark.parametrize(
    "text",
    ["Should I run the request to install updates, since it may fix this?", "Should I install the updates now?", "I can run apt upgrade for you.", "I will install the security patches."],
)
def test_an_offer_to_install_updates_is_caught_by_the_critic(text):
    assert any("install updates" in p for p in check_reply(text, "{}"))


@pytest.mark.parametrize("text", ["You need to run sudo apt upgrade on the server.", "WatchDog cannot install updates; 2 are waiting.", "Should I run it, since a restart may fix this?"])
def test_saying_what_the_owner_must_do_is_fine(text):
    assert not any("install updates" in p for p in check_reply(text, "{}"))


@pytest.mark.parametrize(
    "question",
    ["Kn see updates kro ge", "kaun se updates karoge", "update kar do", "are my packages outdated?", "install the security patches", "kitne updates baqi hain", "apt upgrade chala do"],
)
def test_talk_about_updates_is_recognised_so_it_is_never_refused(question):
    assert is_update_talk(question)


def test_a_question_about_updates_goes_to_the_agent_with_its_tools_not_to_a_refusal(db, ctx):
    down_site(db)
    llm = ScriptedLLM(plans=[tool_call("get_security"), final()], reply="2 security updates are waiting (openssl, libc6). I cannot install them: run sudo apt upgrade on the server.")
    result = ask("Kn see updates kro ge", ctx, llm)
    assert result.outcome == "answered" and llm.count("classify") == 0  # decided by code: no model call to sort it, no refusal
    assert [s.tool for s in result.steps if s.type == "tool"] == ["get_security"]
    assert "cannot install" in result.reply


def test_the_proposal_note_names_only_the_action_that_was_asked_for():
    from app.agent.propose import note_for

    note = note_for(Proposal(CID, "restart_container", "web", 10), None)
    assert "restart_container on web" in note and "ONLY" not in note and "never offer" not in note  # the rule itself is in the reply prompt
    from app.agent.prompts import reply_prompt

    prompt = reply_prompt("{}")
    assert "Mention ONLY the action named in the facts" in prompt and "runs only after the owner replies approve" in prompt


def test_the_approve_message_on_whatsapp_says_what_it_runs():
    from tests.test_whatsapp import FakeClient, NOW, chat, pending, world

    db, client = world(), FakeClient()
    pending(db)
    chat.handle_inbound(db, client, lambda: ScriptedLLM(), chat.Inbound("wamid.PEND1", "+923001234567", "text", "pending"), NOW)
    bodies = [m[2] for m in client.sent if m[0] == "text"]
    assert bodies and "if approved, it runs `docker restart web`" in bodies[0] and all(m[0] != "buttons" for m in client.sent)
