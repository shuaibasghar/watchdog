"""Asking for the logs in Roman Urdu or English: "logs daikho" is the logs command (not a container named "daikho"), and a long way of
asking is never refused by the model."""

import pytest

from app.agent.graph import is_log_talk
from app.owner_commands import parse


@pytest.mark.parametrize("text", [
    "Logs daikho", "server par jakar logs daikho", "Server par jaker logs dekho", "logs check karo", "mujhe logs batao", "show me the logs", "error logs dikhao",
])
def test_looking_at_the_logs_is_the_logs_command_for_all_containers(text):
    assert parse(text) == ("logs", None)


def test_a_real_container_name_is_still_taken():
    assert parse("logs api") == ("logs", "api")
    assert parse("logs daikho api") == ("logs", "api")


@pytest.mark.parametrize("text", ["delete logs", "logs delete", "logs mita do", "clear the logs"])
def test_removing_logs_is_never_the_logs_command(text):
    assert parse(text) is None


def test_log_talk_is_sent_to_the_logs_tool():
    assert is_log_talk("pichle ghante ke errors logs mein kya the?")
    assert not is_log_talk("is the site up?")
