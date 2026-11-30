"""The critic: a draft that claims something was done, promises a fix or invents a number never reaches the owner."""

import pytest
from app.agent.critic import check_reply
from app.agent.llm import LLMError
from app.agent.schemas import Verdict

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.test_agent_graph import ask, ctx, db, down_site  # noqa: F401 - fixtures and helpers


@pytest.mark.parametrize(
    "text",
    ["I restarted the container.", "We fixed it.", "I have rolled back the release.", "The site has been restarted.", "Maine restart kar diya.", "It will definitely fix this.", "100% sure it is the database.", "Guaranteed to work."],
)
def test_claims_of_having_acted_and_promises_are_found(text):
    assert check_reply(text, "{}")


@pytest.mark.parametrize(
    "text",
    ["The app crashed [E1].", "A restart may help. Should I run it?", "I asked you to approve a restart. Nothing has been done.", "CPU is 91.5 percent.", "Up for 3 hours, 2 restarts."],
)
def test_honest_answers_pass(text):
    assert check_reply(text, '{"cpu": 91.5, "note": "3 hours 2 restarts"}') == []


def test_a_precise_number_that_is_not_in_the_facts_is_found_but_a_small_count_is_not():
    assert check_reply("CPU is 93.2 percent.", '{"cpu": 91.5}')
    assert check_reply("Response time is 1250 ms.", '{"ms": 800}')
    assert check_reply("Two of the 3 checks failed.", '{"checks": 4}') == []
    assert check_reply("You asked about 1250 ms.", "{}", question="is 1250 ms slow?") == []


def run(llm, db, ctx):
    down_site(db)
    return ask("Why is my site down?", ctx, llm)


def llm_with(reply, **kwargs):
    return ScriptedLLM(plans=[tool_call("get_status"), final()], ranking=diagnosis(("container_crash", 0.9, ["E1"])), reply=reply, **kwargs)


def critic_steps(result):
    return [s.summary for s in result.steps if s.type == "critic"]


def test_a_good_answer_is_checked_and_sent_as_it_is(db, ctx):
    llm = llm_with("The app crashed [E1].")
    result = run(llm, db, ctx)
    assert result.reply == "The app crashed [E1]." and critic_steps(result) == ["the answer matches the facts"] and llm.count("review") == 1 and llm.count("write") == 1


def test_a_draft_that_claims_a_fix_is_written_again(db, ctx):
    llm = llm_with("I restarted the container and fixed it.")
    llm.reply_after = None  # the same scripted text comes back: the second draft is also wrong
    result = run(llm, db, ctx)
    # Both drafts are wrong, so the plain answer built from the facts is sent.
    assert "restarted the container and fixed" not in result.reply
    assert "container" in result.reply.lower() and llm.count("write") == 2
    assert any("plain answer" in s for s in critic_steps(result))


def test_the_second_draft_is_used_when_it_is_right(db, ctx):
    answers = iter(["I restarted it, it is fixed.", "The app crashed [E1]."])

    class Twice(ScriptedLLM):
        def write(self, question, instruction):
            self.reply = next(answers)
            return super().write(question, instruction)

    llm = Twice(plans=[tool_call("get_status"), final()], ranking=diagnosis(("container_crash", 0.9, ["E1"])))
    result = run(llm, db, ctx)
    assert result.reply == "The app crashed [E1]." and critic_steps(result)[-1] == "the second draft is fine"


def test_the_checker_model_can_send_a_draft_back_and_its_problem_is_in_the_second_request(db, ctx):
    llm = llm_with("The app crashed [E1].", verdict=Verdict(ok=False, problems=["It says the site is up, the facts say it is down."]))
    result = run(llm, db, ctx)
    assert llm.count("write") == 2 and "site is up" in llm.last("write")[1]
    assert any("checker model" in s for s in critic_steps(result))


def test_a_broken_checker_does_not_stop_the_answer(db, ctx):
    llm = llm_with("The app crashed [E1].", verdict=LLMError("down"))
    result = run(llm, db, ctx)
    assert result.reply == "The app crashed [E1]." and critic_steps(result) == ["the answer matches the facts"]
