"""The assistant stays in its domain: a question that is not about the website or its server is refused before any model is asked."""

import pytest
from app.agent.graph import is_off_topic

from tests.fake_llm import ScriptedLLM
from tests.test_agent_graph import ask, ctx, db  # noqa: F401 - fixtures and helper


@pytest.mark.parametrize(
    "question",
    [
        "What is the capital of Pakistan?", "pakistan ka capital kya hai", "Who is the president of USA?", "tell me a joke", "write me a poem about the sea",
        "cricket score today?", "best biryani recipe", "weather in Karachi", "translate this to French", "bitcoin price now", "who won the world cup",
        "mujhe shayari sunao", "what is the population of India", "kaun hai pakistan ka wazir-e-azam",
    ],
)
def test_plainly_off_topic_questions_are_caught_by_code(question):
    assert is_off_topic(question)


@pytest.mark.parametrize(
    "question",
    [
        "Why is my site slow?", "how is the server doing", "what is CPU steal", "is my website down", "the capital city page on my site returns 500",
        "weather app container keeps restarting", "my api for the movie catalog is slow", "restart the docker container", "hello", "thanks", "kya mera server theek hai",
        "SSL certificate kab expire hoga", "logs dikhao", "is anyone attacking my site", "what packages are outdated",
    ],
)
def test_questions_about_the_site_or_the_server_are_never_caught(question):
    assert not is_off_topic(question)


def test_an_off_topic_question_is_refused_without_the_classifier_or_any_tool(db, ctx):
    llm = ScriptedLLM(reply="I only help with your website and server. Try: how is my site?")
    result = ask("What is the capital of Pakistan?", ctx, llm)
    assert result.outcome == "refused" and result.tool_calls == 0
    assert llm.count("classify") == 0 and llm.count("plan") == 0  # the model was never asked to sort it or to look anything up
    assert [s.summary for s in result.steps if s.type == "intent"] == ["refuse: off topic: not about this website or its server"]
