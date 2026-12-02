"""The answer is in the owner's language: code decides it, tells the model, and the critic refuses an answer in another language (a Dutch
answer to a Roman Urdu question was seen)."""

import pytest
from app.agent.critic import check_reply
from app.agent.language import foreign_language, language_hint, owner_language
from app.owner_commands import parse

DUTCH = "Ik heb gecontroleerd, maar ik ben niet zeker van de loggegevens. Geen enkele tool gaf een bruikbaar antwoord. Je kunt verder kijken naar de foutmeldingen."


@pytest.mark.parametrize("text,expected", [
    ("whole logs bata sakte ho", "roman_urdu"), ("domain kab expire hogee", "roman_urdu"), ("server ki halat kaisi hai", "roman_urdu"),
    ("is my site up", "english"), ("show me the logs please", "english"), ("hi", "english"),
    ("mera site slow kyun hai, can you check the logs", "mixed"), ("what is the status, mujhe batao", "mixed"),
    ("سائٹ کیسی ہے", "urdu"),
])
def test_the_owner_language_is_decided_by_code(text, expected):
    assert owner_language(text) == expected


def test_the_model_is_told_the_language():
    assert "Roman Urdu" in language_hint("whole logs bata sakte ho") and "English" in language_hint("is it up")


def test_a_dutch_answer_is_recognised_and_english_and_roman_urdu_are_not():
    assert foreign_language(DUTCH) == "Dutch"
    assert foreign_language("I checked the logs of the last hour. Nothing looks wrong, but only errors are collected.") is None
    assert foreign_language("Maine logs check kiye. Koi error nahi mila, lekin sirf errors collect hote hain.") is None
    assert foreign_language("لاگز میں کوئی خرابی نہیں") is None
    assert foreign_language("检查了日志") is not None


def test_the_critic_sends_a_foreign_answer_back_for_a_rewrite():
    problems = check_reply(DUTCH, "facts", "whole logs bata sakte ho")
    assert problems and "Dutch" in problems[0] and "Roman Urdu" in problems[0]
    assert not check_reply("I checked the logs. No errors.", "No errors.", "show me the logs")


@pytest.mark.parametrize("text", ["whole logs bata sakte ho", "poore logs dikhao", "can you show me the full logs", "logs mil sakte hain"])
def test_asking_for_the_whole_logs_is_the_logs_command(text):
    assert parse(text) == ("logs", None)
