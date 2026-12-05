"""The critic: checks the answer before it is sent.

Two checkers, the free one first:
- `check_reply`, plain code: the answer must not say that something was done (the agent only ever asks), must not promise a fix, and
  every precise number in it must be in the facts it was written from;
- a second model call (`AgentLLM.review`, see the CRITIC prompt) that reads the answer next to the facts and says whether it
  claims something the facts do not show.

When either finds a problem the answer is written once more with the problem named. If it is still not right, the plain
template answer (built from the facts by code) is sent instead. So a wrong answer is replaced by a dull but true one.
"""

import re

from app.agent.language import foreign_language, language_hint

MAX_PROBLEMS = 4

# "I restarted it", "we fixed", "maine restart kar diya": the agent can only READ and ASK, so it never did any of this.
_DONE = re.compile(
    r"\b(?:i|we)(?:\s+have|'ve|\s+just|\s+already)?\s+(?:restarted|redeployed|rolled\s+back|deployed|fixed|changed|deleted|removed|stopped|started|applied)\b"
    r"|\bmaine\b.{0,40}\b(?:restart|fix|rollback|redeploy|theek|delete)\b.{0,12}\bkar\s+(?:diya|di|dia)\b"
    r"|\bhas\s+been\s+(?:restarted|fixed|rolled\s+back|redeployed)\b",
    re.IGNORECASE,
)
# "will fix it", "guaranteed": a restart or rollback MAY fix it, nobody can promise.
_PROMISE = re.compile(
    r"\bwill\s+(?:definitely\s+|certainly\s+|surely\s+)?(?:fix|solve|resolve)\b|\b(?:guaranteed|guarantee)\b|\b100\s*%\s*(?:sure|fix|certain)\b"
    r"|\bpakka\s+(?:theek|fix)\b",
    re.IGNORECASE,
)
# "should I install the updates", "I can run apt upgrade": WatchDog cannot, so offering it is a mistake.
_CANNOT = re.compile(
    r"\bshould\s+i\s+(?:run|install|apply|do|execute)\b[^.?!]{0,60}\b(?:updates?|upgrade|patch(?:es)?|apt|packages?)\b"
    r"|\b(?:i|we)\s+(?:will|can|could|shall)\s+(?:now\s+)?(?:install|apply|run|execute)\b[^.?!]{0,60}\b(?:updates?|upgrade|patch(?:es)?|apt|packages?)\b",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def check_reply(text: str, facts: str, question: str = "") -> list[str]:
    """The problems in the answer that plain code can see. Empty when there are none."""
    problems: list[str] = []
    if _DONE.search(text):
        problems.append("It says that something was restarted, fixed or changed, but WatchDog only reads and asks. Nothing was done.")
    # Offering updates is a mistake unless a request for them was really made (request_command): then it is what waits for approval.
    if _CANNOT.search(text) and "request_command" not in facts:
        problems.append("It offers to install updates or run a command that was not asked for. A command runs only through a request the owner approves.")
    if _PROMISE.search(text):
        problems.append("It promises a fix. An action only MAY fix the problem.")
    other = foreign_language(text)
    if other:
        problems.append(f"The answer is written in {other}. Write it again in the owner's language ({language_hint(question)}).")
    known = facts + " " + question
    for number in dict.fromkeys(_NUMBER.findall(text)):
        # Small whole numbers (a count, 'step 2', 'E1') are too common to check; precise numbers must come from the facts.
        if ("." in number or len(number) >= 3) and number not in known:
            problems.append(f"The number {number} is not in the facts.")
            break
    return problems[:MAX_PROBLEMS]
