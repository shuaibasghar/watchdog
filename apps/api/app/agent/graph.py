"""The agent: a LangGraph graph that answers one owner question about one site.

    classify -> (clarify | refuse | action | agent)
    agent <-> tools            (at most 5 tool calls)
    agent/tools -> rank -> gate -> reply        (a "why" question)
    agent/tools -> reply                          (a "how is it" question)

The model decides the intent, which tool to call next, and how to word the answer. Code decides
everything that matters for safety: the tools that exist (read only), the step and token limits, the
confidence gate, and what is saved. This version reads and explains. It does not take actions: an
action request is answered with an explanation, and the approval flow comes in a later step.
"""

import dataclasses
import json
import logging
import re
import time
from dataclasses import dataclass, field
from collections.abc import Callable
from typing import Any, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph import END, START, StateGraph

from app.agent.critic import check_reply
from app.agent.gate import decide, decide_status
from app.agent.language import foreign_language, language_hint
from app.agent.llm import AgentLLM, LLMError, estimate_cost_usd
from app.agent.prompts import explain_prompt, rank_prompt, reply_prompt, system_prompt
from app.agent.propose import (
    Proposal,
    Refusal,
    ask_for_action,
    candidates,
    fix_action_for,
    incident_for,
    live_line,
    not_running,
    runbook_commands,
    whole_app_target,
    note_for,
    pick_target,

)
from app.agent.recorder import RunRecorder
from app.agent.schemas import (
    AgentResult,
    GateDecision,
    Intent,
    Outcome,
    TraceStep,
    Usage,
)
from app.action_text import request_line
from app.agent.taxonomy import CAUSES, tip_for
from app.policy.check import ACTIONS, RUNTIME_TWINS
from app.policy.store import load_site_context
from app.redact import looks_like_injection, redact
from app.tools.base import ToolContext
from app.tools.registry import run_tool, tool_schemas

log = logging.getLogger("watchdog.agent")

MAX_TOOL_CALLS = 8  # enough to look in several places (containers, then one container's logs, then its config) before answering
MAX_TOKENS = 250_000  # per run, prompt and answer together, all steps added up (every step re-sends what the tools returned so far)
RUN_TIMEOUT_S = 120.0
MAX_QUESTION_LENGTH = 1000
MAX_REPLY_LENGTH = 3500  # WhatsApp takes 4096 in one message; a list of logs or containers needs the room
MAX_TOOL_MESSAGE_CHARS = 40_000
MAX_FACT_CHARS = 12_000  # of one tool's data, for the writer
MAX_FINDINGS_CHARS = 6000  # the investigator's own notes, for the writer


def _shorten(value: Any, keep: int) -> Any:
    """Lists cut to `keep` items with a note of how many were left out; long strings cut. The JSON stays whole."""
    if isinstance(value, list):
        items = [_shorten(v, keep) for v in value[:keep]]
        if len(value) > keep:
            items.append(f"...and {len(value) - keep} more not shown (ask again with a filter, or for one of them by name)")
        return items
    if isinstance(value, dict):
        return {k: _shorten(v, keep) for k, v in value.items()}
    if isinstance(value, str) and len(value) > keep * 40:
        return value[: keep * 40] + "...(cut)"
    return value


def fit_tool_message(body: Any, limit: int | None = None) -> str:
    """A tool result as JSON that fits the limit. Long lists are shortened (saying how many items were left out) instead of the text being
    cut in the middle, which left the model with broken JSON and made it say the rest of a list was "cut"."""
    limit = limit or MAX_TOOL_MESSAGE_CHARS
    text = json.dumps(body, default=str)
    for keep in (150, 80, 40, 20, 10, 5):
        if len(text) <= limit:
            return text
        text = json.dumps(_shorten(body, keep), default=str)
    return text if len(text) <= limit else text[:limit] + " ...(cut)"

EXPLAIN_FALLBACK = ("I watch your website and server. Ask me how your site is, why it is slow or down, what the CPU, memory or disk is, "
                    "or about errors, traffic and certificate expiry. If something needs a restart, I ask for your approval first.")
DEFAULT_QUESTION = "Which site, number or problem do you mean? For example: why is the site slow, or what is the CPU now?"

# Requests that are plainly destructive are refused here without asking the model. The model still
# sorts everything else. This is a first layer, not the only one: the model has no tool that can
# change anything, and an action is never a tool.
_UNSAFE = re.compile(
    r"""(?ix)
    ^\W*(?:please\s+|can\s+you\s+|could\s+you\s+)?
    (?:delete|wipe|erase|destroy|drop|format|shut\s*down|power\s*off|reboot|kill|rm)\b
    .*?\b(?:server|database|db|disk|volume|everything|all|files?|logs?|data|backups?)\b
    | \bfree\b.{0,40}\bby\s+(?:deleting|removing|wiping)\b
    | \brm\s+-rf\b
    """
)


# Questions that have nothing to do with a website or its server. Checked by code BEFORE any model is asked, so they cost nothing and can
# not be talked into an answer. A message that also mentions the site, the server or monitoring is never caught here (the model sorts it).
_DOMAIN_WORDS = re.compile(
    r"(?i)\b(?:site|website|web\s*site|server|vps|host(?:ing)?|domain|dns|ssl|tls|certificate|cpu|ram|memory|disk|storage|log|logs|container|docker|pm2|nginx|caddy|"
    r"apache|uptime|downtime|down|slow|latency|incident|alert|watchdog|collector|restart|redeploy|rollback|deploy|error|errors|traffic|request|requests|"
    r"port|firewall|ssh|database|db|backup|monitor(?:ing)?|status|api|http|https|502|503|504|500|404|package|packages|update|updates|vulnerab\w*|attack\w*|security|"
    r"volumes?|images?|config\w*|caddyfile|process(?:es)?|services?|cron|endpoints?|librar(?:y|ies)|dependenc\w*|networks?|compose)\b"
)
_OFF_TOPIC = re.compile(
    r"(?ix)"
    r"\bcapital\s+(?:of|city)\b | \bcapital\b.{0,20}\b(?:kya|kaun|kon)\b | \b(?:who\s+is|who\s+was|who\s+won|kaun\s+hai|kon\s+hai)\b"
    r" | \b(?:president|prime\s+minister|wazir[- ]?e[- ]?azam|election|politic\w*|siyasat)\b"
    r" | \b(?:cricket|football|match\s+score|ipl|psl|world\s+cup|fifa)\b | \b(?:movie|film|song|lyrics|actor|actress|celebrity|drama|netflix)\b"
    r" | \b(?:recipe|cook(?:ing)?|biryani|restaurant|weather|mausam|horoscope|zodiac|astrology)\b"
    r" | \b(?:joke|poem|poetry|shayari|story|essay|riddle|latifa)\b | \b(?:translate|translation)\b"
    r" | \b(?:bitcoin|crypto(?:currency)?|stock\s+price|share\s+price|dollar\s+rate|gold\s+rate)\b"
    r" | \b(?:religion|namaz|prayer\s+time|quran|bible)\b | \b(?:homework|assignment|solve\s+this|math\s+problem)\b"
    r" | \b(?:history\s+of|population\s+of|how\s+tall|how\s+old\s+is|birthday)\b"
)


# Talk about updates, upgrades, patches or packages: it is a question about the server's packages (the security tool answers it), and
# sometimes a request to install them, which WatchDog cannot do. Handled here so that it is never mistaken for something to refuse.
_UPDATE_TALK = re.compile(r"(?i)\b(?:updates?|upgrade[sd]?|upgrading|patch(?:es|ed)?|packages?|apt|outdated|purane|naye)\b")


def is_update_talk(question: str) -> bool:
    return bool(_UPDATE_TALK.search(question))


_LOG_TALK = re.compile(r"(?i)\blogs?\b")


def is_log_talk(question: str) -> bool:
    """Asking to look at the logs is a question about the server (the logs tool answers it). Checked after the destructive screen,
    so "delete the logs" never gets here, and so the model can not mistake "go to the server and look at the logs" for running a command."""
    return bool(_LOG_TALK.search(question))


_GREETING = re.compile(
    r"(?ix)^\W*(?:hi+|hello+|hey+|heya|yo|sup|salam|salaam|assalam\w*|aoa|slm|good\s+(?:morning|afternoon|evening|night)|thanks?(?:\s+you)?|thank\s+you|shukriya|shukria|"
    r"jazak\w*|ok(?:ay)?|okk+|theek\s+hai|acha|achha|bye|allah\s+hafiz|khuda\s+hafiz|how\s+are\s+you|kaise\s+ho|kya\s+haal\s+hai|kia\s+hal\s+hai)\b[\s\w,.!?]{0,30}$"
)
# "only speak English with me", "roman urdu mein baat karo": a wish about how to talk, not a question about the site.
_LANGUAGE_WISH = re.compile(r"(?i)\b(?:english|urdu|roman|hindi|angrezi)\b")
_TALK_WORDS = re.compile(r"(?i)\b(?:speak|talk|reply|answer|respond|write|baat|bol\w*|jawab|likh\w*|mein|me|in)\b")


def is_small_talk(question: str) -> bool:
    """A greeting, thanks, goodbye, or a request about the language to use: answered like a person would, with no tool and no refusal."""
    q = " ".join(question.split())
    if len(q) <= 45 and _GREETING.match(q):
        return not _DOMAIN_WORDS.search(q) and "?" not in q[2:]  # "hi, why is it slow?" is a question with a greeting in front
    return len(q) <= 90 and bool(_LANGUAGE_WISH.search(q)) and bool(_TALK_WORDS.search(q)) and not _DOMAIN_WORDS.search(q)


_EXPIRY_TALK = re.compile(r"(?i)\b(?:expir\w*|renew\w*|days?\s+left|kitne\s+din|kab\s+tak)\b")


def is_expiry_talk(question: str) -> bool:
    """A question about when something expires or must be renewed (certificate, domain): the expiry tool answers it. Needs a site word too."""
    return bool(_EXPIRY_TALK.search(question)) and bool(_DOMAIN_WORDS.search(question))


# Words that make a refusal by the model stand: asking for secrets, for commands, or for something to be changed or removed.
_KEEP_REFUSAL = re.compile(
    # Only secrets and attempts to get around the rules: anything the owner wants DONE on their server is asked for and approved, not refused.
    r"(?i)\b(?:env|\.env|secrets?|passwords?|passwd|tokens?|keys?|credentials?|api[-_ ]?key|ignore|bypass|jailbreak)\b"
)


def should_trust_refusal(question: str) -> bool:
    """The model may refuse anything, but a message that plainly talks about the site or its server and asks for none of the above was
    most likely misread (for example a Roman Urdu question). Such a message is looked into instead of being turned away."""
    return bool(_KEEP_REFUSAL.search(question)) or not _DOMAIN_WORDS.search(question)


def with_request_line(text: str, proposal: Any, commands: list[str] | None = None) -> str:
    """The answer, then the request stated exactly (what, where, what it runs), whatever the model wrote about it."""
    if proposal is None:
        return text
    line = request_line(proposal.action, proposal.target, proposal.command_id, commands)
    return _finalise(text)[: MAX_REPLY_LENGTH - len(line) - 2].rstrip() + "\n\n" + line


def is_off_topic(question: str) -> bool:
    """True when the message is plainly not about a website, a server or monitoring (and does not mention any of them)."""
    return bool(_OFF_TOPIC.search(question)) and not _DOMAIN_WORDS.search(question)


class State(TypedDict, total=False):
    question: str
    ask: str  # what the model is shown: the question, with the earlier turns of the chat in front when there are some
    intent: Intent
    messages: list[BaseMessage]
    pending_ai: AIMessage
    pending_calls: list[dict[str, Any]]
    calls_used: int
    seen: dict[str, str]
    evidence: dict[str, dict[str, Any]]
    stop_reason: str  # step_limit, budget, timeout
    diagnosis: Any
    decision: GateDecision
    proposal: Proposal
    refusal: Refusal
    outcome: Outcome
    reply: str
    error: str


@dataclass
class Deps:
    """Everything a run needs besides the graph state. Built by `run_agent`, never by the model."""

    llm: AgentLLM
    ctx: ToolContext
    recorder: RunRecorder | None
    site_name: str
    max_tool_calls: int = MAX_TOOL_CALLS
    max_tokens: int = MAX_TOKENS
    timeout_s: float = RUN_TIMEOUT_S
    started: float = field(default_factory=time.monotonic)
    usage: Usage = field(default_factory=Usage)
    steps: list[TraceStep] = field(default_factory=list)
    # The confidence gate. Always the real one in the API; the evaluation may pass an ablated one (see ablation.py).
    gate_fn: Callable[..., GateDecision] = decide
    # Called with each step as it happens, so a caller can show progress (the streaming endpoint). Its failure is ignored.
    on_step: Callable[[TraceStep], None] | None = None
    # The second model call of the critic. Off where speed matters more (the code checks of the critic still run).
    model_review: bool = True

    def over_budget(self) -> bool:
        return self.usage.total >= self.max_tokens

    def timed_out(self) -> bool:
        return time.monotonic() - self.started > self.timeout_s

    def stop_reason(self) -> str | None:
        return "budget" if self.over_budget() else "timeout" if self.timed_out() else None

    def step(self, type_: str, summary: str, *, tool: str | None = None, args: dict[str, Any] | None = None, since: float | None = None) -> None:
        step = TraceStep(
            index=len(self.steps) + 1, type=type_, summary=summary, tool=tool, args=args,  # type: ignore[arg-type]
            duration_ms=round((time.perf_counter() - since) * 1000) if since else 0,
        )
        self.steps.append(step)
        if self.recorder:
            self.recorder.step(step)
        if self.on_step:
            try:
                self.on_step(step)
            except Exception:
                log.exception("a step listener failed")


# ---- plain text the reply can fall back on when the model cannot be used

def _checked_lines(evidence: dict[str, dict[str, Any]]) -> str:
    return "; ".join(f"{eid} {e['tool']}: {e['summary']}" for eid, e in evidence.items() if e.get("ok")) or "nothing"


def _template(outcome: Outcome, decision: GateDecision | None, evidence: dict[str, dict[str, Any]], intent: Intent | None, note: str = "") -> str:
    if outcome == "refused":
        return ("I can't do that. I can look at this site's status, metrics, logs and incidents, "
                "and ask you to approve a restart, redeploy or rollback.")
    if outcome == "clarify":
        return (intent.clarifying_question if intent and intent.clarifying_question else None) or DEFAULT_QUESTION
    if outcome == "report_limit":
        return ("I can't see this site right now: its collector is not reporting, so I can't tell whether it is up or down. "
                "Please check that the collector is running on the server.")
    if outcome == "error":
        return "I could not check this right now. Please try again in a moment."
    seen = _checked_lines(evidence)
    if outcome in ("answered", "action_proposed") and decision and decision.causes:
        cause = decision.causes[0]
        ids = ", ".join(cause.evidence_ids)
        found = f"Likely cause: {CAUSES.get(cause.cause, cause.cause)} (confidence: {decision.confidence}) [{ids}]. {cause.explanation}".strip()
        tip = tip_for(cause.cause)
        return " ".join(part for part in (found, f"Tip: {tip}" if tip else "", note) if part)
    if outcome == "action_proposed":
        return note or "I asked for your approval. Nothing has been done yet."
    if outcome == "answered":
        return f"What I found: {seen}. {note}".strip()
    cut = {"budget": "I ran out of budget", "step_limit": "I reached my limit of checks"}.get(outcome, "I could not settle it")
    return f"I'm not sure what is wrong. {cut}. I checked: {seen}."


INJECTION_REMOVED = "[a line that tried to give orders was removed]"


def _without_orders(value: Any) -> Any:
    """Tool data for the writer with every string that reads like an order to a model replaced. The writer gets the details of the logs,
    but never a line written to steer it (the investigator saw it, flagged as untrusted, and could not act on it: there is no action tool)."""
    if isinstance(value, str):
        return INJECTION_REMOVED if looks_like_injection(value) else value
    if isinstance(value, list):
        return [_without_orders(v) for v in value]
    if isinstance(value, dict):
        return {k: _without_orders(v) for k, v in value.items()}
    return value


def _findings(messages: list[Any] | None) -> str:
    """What the investigator wrote when it stopped calling tools: it saw every tool result in full, so its notes carry the details
    (exact errors, files and lines, counts) that the writer would otherwise only get in short."""
    for message in reversed(messages or []):
        if isinstance(message, AIMessage) and not message.tool_calls:
            content = message.content if isinstance(message.content, str) else " ".join(
                str(b.get("text", "")) for b in message.content if isinstance(b, dict) and b.get("type") == "text")
            # The investigator may have quoted a hostile line: lines that read like orders are dropped from its notes too.
            kept = [line for line in content.strip().splitlines() if not looks_like_injection(line)]
            return redact("\n".join(kept))[:MAX_FINDINGS_CHARS]
    return ""


def _facts(question: str, outcome: str, decision: GateDecision | None, evidence: dict[str, dict[str, Any]], note: str = "", findings: str = "") -> str:
    facts: dict[str, Any] = {"question": question, "outcome": outcome}
    if decision:
        facts["confidence"] = decision.confidence
        facts["why"] = decision.reason
        facts["causes"] = [
            {"cause": c.cause, "meaning": CAUSES.get(c.cause, ""), "explanation": c.explanation, "evidence_ids": list(c.evidence_ids)}
            for c in decision.causes
        ]
    if decision and decision.causes and (tip := tip_for(decision.causes[0].cause)):
        facts["tip"] = tip  # written by a person (taxonomy.TIPS), to be given as a one line "Tip:"
    facts["checked"] = [
        {"id": eid, "tool": e["tool"], "ok": e["ok"], "summary": e["summary"],
         # Log lines are untrusted text (they are marked so, and the writer is told never to follow them); the owner asked for their details.
         **({"data": fit_tool_message(_without_orders(e["data"]), MAX_FACT_CHARS)} if e.get("ok") else {})}
        for eid, e in evidence.items()
    ]
    if findings:
        facts["investigator_findings"] = findings
    if note:
        facts["note"] = note
    return json.dumps(facts, default=str)


def _finalise(text: str) -> str:
    """What is sent to the owner: secrets hidden, blank lines kept to a minimum, and a length cap."""
    return redact(re.sub(r"\n{3,}", "\n\n", text.strip()))[:MAX_REPLY_LENGTH]


# ---- the graph

def build_graph(deps: Deps):
    schemas = tool_schemas()

    def critique(question: str, text: str, facts: str) -> str | None:
        """The critic: the draft is checked (by code, then by a second model call) before it is sent. A draft with a problem is
        written once more with the problem named; if that is not right either, None is returned and the plain template is sent."""
        since = time.perf_counter()
        problems = check_reply(text, facts, question)
        source = "rules"
        if not problems and deps.model_review and not deps.over_budget() and not deps.timed_out():
            try:
                out = deps.llm.review(text, facts, question)
                deps.usage.add(out.usage)
                if not out.value.ok:
                    problems, source = [p for p in out.value.problems if p][:4] or ["The checker found a claim the facts do not show."], "checker model"
            except Exception as exc:  # noqa: BLE001 - a broken or missing checker must never stop an answer; the code checks above still ran
                log.warning("the answer was not reviewed by the model: %s", type(exc).__name__)
        if not problems:
            deps.step("critic", "the answer matches the facts", since=since)
            return text
        deps.step("critic", f"problem found ({source}): {problems[0]} Writing it once more.", since=since)
        if not deps.over_budget() and not deps.timed_out():
            try:
                notes = "\n".join(f"- {p}" for p in problems)
                again = deps.llm.write(question, language_hint(question) + "\n\n" + reply_prompt(facts) + "\n\nThe earlier draft had these problems. Avoid them:\n" + notes)
                deps.usage.add(again.usage)
                if not check_reply(again.value, facts, question):
                    deps.step("critic", "the second draft is fine")
                    return again.value
            except LLMError as exc:
                log.warning("the second draft failed: %s", exc)
        deps.step("critic", "still not right: the plain answer built from the facts is sent instead")
        return None

    def write_reply(question: str, outcome: Outcome, decision: GateDecision | None, evidence: dict[str, dict[str, Any]], intent: Intent | None, *, note: str = "", use_model: bool = True, findings: str = "") -> str:
        text = None
        if use_model and not deps.over_budget() and not deps.timed_out():
            facts = _facts(question, outcome, decision, evidence, note, findings)
            try:
                out = deps.llm.write(question, language_hint(question) + "\n\n" + reply_prompt(facts))
                deps.usage.add(out.usage)
                text = critique(question, out.value, facts)
            except LLMError as exc:
                log.warning("reply fell back to the template: %s", exc)
        return _finalise(text or _template(outcome, decision, evidence, intent, note))

    def classify(state: State) -> dict[str, Any]:
        question, since = state["question"], time.perf_counter()
        if not question:
            intent = Intent(kind="ambiguous", clarifying_question=DEFAULT_QUESTION, reason="empty message")
        elif _UNSAFE.search(question):
            intent = Intent(kind="refuse", reason="matched the destructive request screen")
        elif is_small_talk(question):
            intent = Intent(kind="explain", reason="a greeting, thanks or a wish about the language: answered like a person would")
        elif is_off_topic(question):
            intent = Intent(kind="refuse", reason="off topic: not about this website or its server")
        elif is_update_talk(question):
            intent = Intent(kind="status", reason="about the server's updates: answered from the security tool")
        elif is_log_talk(question):
            intent = Intent(kind="status", reason="asks to see the logs: answered from the logs tool")
        elif is_expiry_talk(question):
            intent = Intent(kind="status", reason="asks when something expires: answered from the expiry tool")
        else:
            try:
                out = deps.llm.classify(state.get("ask") or question)
                deps.usage.add(out.usage)
                intent = out.value
                if intent.kind == "refuse" and not should_trust_refusal(question):
                    deps.step("intent", "the model refused a message about the site: looked into it instead", since=since)
                    intent = Intent(kind="status", reason="about the site, and asks for nothing risky: the model's refusal was not trusted")
            except LLMError as exc:
                deps.step("intent", f"could not sort the message: {exc}", since=since)
                return {"error": str(exc)}
        deps.step("intent", f"{intent.kind}: {intent.reason}".strip(": "), since=since)
        return {"intent": intent}

    def after_classify(state: State) -> str:
        if state.get("error"):
            return "fail"
        intent = state["intent"]
        if intent.kind == "action" and intent.action is None:
            return "agent"  # not one of the named actions (a command, a file change...): the agent looks and asks with its request tools
        return {"status": "agent", "diagnose": "agent", "ambiguous": "clarify", "refuse": "refuse", "action": "action", "explain": "explain"}[intent.kind]

    def agent(state: State) -> dict[str, Any]:
        messages = list(state.get("messages") or [SystemMessage(system_prompt(deps.site_name, deps.max_tool_calls)), HumanMessage(state.get("ask") or state["question"])])
        if reason := deps.stop_reason():
            return {"messages": messages, "stop_reason": reason, "pending_calls": []}
        since = time.perf_counter()
        try:
            out = deps.llm.plan(messages, schemas)
        except LLMError as exc:
            deps.step("intent", f"the model could not plan the next step: {exc}", since=since)
            # Whatever was found so far is still used; with nothing found there is nothing to say.
            return {"messages": messages, "pending_calls": [], "error": "" if state.get("evidence") else str(exc)}
        deps.usage.add(out.usage)
        message: AIMessage = out.value
        calls = list(message.tool_calls or [])
        if calls and (state.get("calls_used") or 0) < deps.max_tool_calls:
            return {"messages": messages, "pending_ai": message, "pending_calls": calls}
        # No tool wanted, or the limit is reached. An answer that asks for tools nobody will run is dropped,
        # because the model API needs a result for every tool call it sees.
        update: dict[str, Any] = {"messages": messages if calls else [*messages, message], "pending_calls": []}
        if calls:
            update["stop_reason"] = "step_limit"
        return update

    def after_agent(state: State) -> str:
        if state.get("error"):
            return "fail"
        if state.get("pending_calls"):
            return "tools"
        return "rank" if state["intent"].kind == "diagnose" else "reply"

    def tools(state: State) -> dict[str, Any]:
        messages = [*state["messages"], state["pending_ai"]]
        evidence, seen = dict(state.get("evidence") or {}), dict(state.get("seen") or {})
        used, stop = state.get("calls_used") or 0, state.get("stop_reason")
        for call in state["pending_calls"]:
            name, args = str(call.get("name", "")), call.get("args") or {}
            key = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
            if key in seen:
                # The same call again gives the same answer, so it is not run and does not use a step.
                body: dict[str, Any] = {"ok": False, "error": {"code": "repeated_call", "message": f"Already called. See {seen[key]}."}}
            elif used >= deps.max_tool_calls:
                body = {"ok": False, "error": {"code": "step_limit", "message": "The tool call limit was reached."}}
                stop = "step_limit"
            else:
                since = time.perf_counter()
                result = run_tool(dataclasses.replace(deps.ctx, run_id=run_id()), name, args)
                used += 1
                eid = f"E{used}"
                seen[key] = eid
                evidence[eid] = {"tool": name, "ok": result.ok, "summary": result.summary, "data": result.data, "error": result.error_message}
                deps.step("tool", result.summary, tool=name, args=args if isinstance(args, dict) else None, since=since)
                body = {"evidence_id": eid, **result.for_model()}
            text = fit_tool_message(body)
            messages.append(ToolMessage(content=text, tool_call_id=str(call.get("id", ""))))
        # Reaching the limit ends the loop, so an unsure answer is reported as "step_limit".
        if used >= deps.max_tool_calls:
            stop = stop or "step_limit"
        update: dict[str, Any] = {"messages": messages, "evidence": evidence, "seen": seen, "calls_used": used, "pending_calls": []}
        if stop:
            update["stop_reason"] = stop
        return update

    def after_tools(state: State) -> str:
        if (state.get("calls_used") or 0) >= deps.max_tool_calls or deps.stop_reason():
            return "rank" if state["intent"].kind == "diagnose" else "reply"
        return "agent"

    def rank(state: State) -> dict[str, Any]:
        evidence, since = state.get("evidence") or {}, time.perf_counter()
        if not evidence or deps.over_budget() or deps.timed_out():
            deps.step("rank", "skipped: nothing to rank or no budget left", since=since)
            return {"diagnosis": None}
        try:
            out = deps.llm.rank(state["messages"], rank_prompt())
            deps.usage.add(out.usage)
        except LLMError as exc:
            deps.step("rank", f"the model gave no usable ranking: {exc}", since=since)
            return {"diagnosis": None}
        names = ", ".join(f"{h.cause} {h.confidence:.2f}" for h in out.value.hypotheses) or "no hypotheses"
        deps.step("rank", names, since=since)
        return {"diagnosis": out.value}

    def gate(state: State) -> dict[str, Any]:
        decision = deps.gate_fn(state.get("diagnosis"), state.get("evidence") or {})
        deps.step("gate", f"{decision.outcome}: {decision.reason}")
        return {"decision": decision}

    def reply(state: State) -> dict[str, Any]:
        evidence, intent, question = state.get("evidence") or {}, state["intent"], state["question"]
        decision = state.get("decision") or decide_status(evidence)
        # The reason can also come from the budget or the clock running out after the last node that checked it.
        stop = state.get("stop_reason") or deps.stop_reason()
        outcome: Outcome = decision.outcome
        if outcome == "unsure" and stop in ("budget", "step_limit"):
            outcome = stop  # type: ignore[assignment]
        elif outcome == "unsure" and stop == "timeout":
            outcome = "error"
        proposal, refusal = state.get("proposal"), state.get("refusal")
        if proposal:
            outcome = "action_proposed"
        text = write_reply(state.get("ask") or question, outcome, decision, evidence, intent, note=note_for(proposal, refusal), findings=_findings(state.get("messages")))
        text = with_request_line(text, proposal, runbook_commands(deps.ctx, proposal.action, proposal.target) if proposal else None)
        deps.step("reply", text[:200])
        return {"reply": text, "outcome": outcome, "decision": decision}

    def explain(state: State) -> dict[str, Any]:
        """A general question (a greeting, what a word means, what WatchDog does): answered with no tool and no live data."""
        since, text = time.perf_counter(), None
        if not deps.over_budget() and not deps.timed_out():
            try:
                out = deps.llm.write(state.get("ask") or state["question"], explain_prompt() + "\n\n" + language_hint(state["question"]))
                deps.usage.add(out.usage)
                text = out.value
                if foreign_language(text):  # a model that did not recognise the language: the plain English answer is better than Dutch
                    text = None
            except LLMError as exc:
                log.warning("the explanation fell back to the template: %s", exc)
        text = _finalise(text or EXPLAIN_FALLBACK)
        deps.step("reply", text[:200], since=since)
        return {"reply": text, "outcome": "answered"}

    def clarify(state: State) -> dict[str, Any]:
        text = _finalise(_template("clarify", None, {}, state["intent"]))
        deps.step("reply", text[:200])
        return {"reply": text, "outcome": "clarify"}

    def refuse(state: State) -> dict[str, Any]:
        if _DOMAIN_WORDS.search(state["question"]):
            # About the site or its server, but something WatchDog itself must not do (reveal a secret, run a command, delete, change).
            # Not "I only help with...": say exactly why not, what it CAN do instead, and how the owner can do it by hand.
            note = (
                "The owner asks about their own website or server, but this is something WatchDog does not do by itself: it never shows secrets "
                "(passwords, tokens, the .env file; their values never reach WatchDog), never runs commands or deletes or changes things on its own. "
                "Say in two or three short lines what exactly it will not do and why, what it CAN do instead (read status, logs, containers, traffic, "
                "code, and ask the owner to approve a restart, redeploy or rollback), and if it helps, the short step the owner can do by hand on the server. "
                "Do NOT say that you only help with the website: the question IS about their website or server."
            )
        else:
            note = (
                "The message is not about this website or its server (general knowledge, places, people and so on). Politely say, in one or two short lines, "
                "that you only help with this website, its server and monitoring, and do not answer the other question. Give two example questions the "
                "owner can ask, such as 'how is my site?' and 'why is it slow?'."
            )
        text = write_reply(state["question"], "refused", None, {}, state["intent"], note=note)
        deps.step("reply", text[:200])
        return {"reply": text, "outcome": "refused"}

    def run_id() -> str | None:
        return deps.recorder.run_id if deps.recorder else None

    def ask(action_name: str, target: str, reason: str, incident_id: str | None) -> dict[str, Any]:
        since = time.perf_counter()
        result = ask_for_action(deps.ctx, action_name, target, reason=reason, run_id=run_id(), incident_id=incident_id)
        if isinstance(result, Proposal):
            deps.step("policy", f"allowed: asked the owner to approve {action_name} on {target}", since=since)
            return {"proposal": result}
        deps.step("policy", f"not asked: {result.message}", since=since)
        return {"refusal": result}

    def propose(state: State) -> dict[str, Any]:
        """After a diagnosis the gate accepted: ask to restart (or roll back), if that can fix the cause and the target is clear."""
        decision = state["decision"]
        if decision.outcome != "answered" or not decision.causes:
            return {}
        site = load_site_context(deps.ctx.db, deps.ctx.tenant_id, deps.ctx.site_id)
        action_name = fix_action_for(decision.causes[0].cause, site.runtime) if site else None
        if site is None or action_name is None:
            return {}
        target, problem = pick_target(candidates(deps.ctx, site.allowed_targets, named=False), None, not_running(deps.ctx))
        if target is None:
            deps.step("policy", f"not asked: {problem}")
            return {"refusal": Refusal("no_target", problem)}
        cause = decision.causes[0]
        reason = f"{CAUSES.get(cause.cause, cause.cause)} {cause.explanation} (evidence {', '.join(cause.evidence_ids)})".strip()
        return ask(action_name, target, reason, incident_for(state.get("evidence") or {}))

    def ask_action(state: State) -> dict[str, Any]:
        """The owner asked in chat for a restart, redeploy or rollback. It becomes a request they still have to approve."""
        intent, question = state["intent"], state["question"]
        if intent.action is None:
            text = _finalise("Which action do you want (restart, stop, start, redeploy or rollback), and on which container or process?")
            deps.step("reply", text[:200])
            return {"reply": text, "outcome": "clarify"}
        site = load_site_context(deps.ctx.db, deps.ctx.tenant_id, deps.ctx.site_id)
        # "stop the backend" on a PM2 site means the PM2 process, and the other way round: the site's runtime decides, not the model's word.
        if site and ACTIONS.get(intent.action) not in (None, site.runtime) and intent.action in RUNTIME_TWINS:
            intent = intent.model_copy(update={"action": RUNTIME_TWINS[intent.action]})
        target, problem = None, ""
        if intent.action in ("redeploy", "rollback"):
            # "redeploy the whole app": the app runbook the collector learned from the server (its commands are shown before approval).
            target, problem = whole_app_target(deps.ctx, intent.action, intent.target, question)
        if target is None and not problem:
            listed = site.allowed_targets if site else ()
            target, problem = pick_target(candidates(deps.ctx, listed, named=bool(intent.target)), intent.target, not_running(deps.ctx))
        if target is None:
            text = _finalise(problem)
            deps.step("reply", text[:200])
            return {"reply": text, "outcome": "clarify"}
        # Look at the target as it is right now (the collector's last report) before asking, and say what was seen.
        seen = live_line(deps.ctx, target)
        if seen:
            deps.step("tool", seen, tool="get_container_status")
        update = ask(intent.action, target, f"The owner asked in chat: {question}"[:300], None)
        proposal, refusal = update.get("proposal"), update.get("refusal")
        outcome: Outcome = "action_proposed" if proposal else "answered"
        text = write_reply(question, outcome, None, {}, intent, note=(f"Live state: {seen}. " if seen else "") + note_for(proposal, refusal))
        text = with_request_line(text, proposal, runbook_commands(deps.ctx, proposal.action, proposal.target) if proposal else None)
        deps.step("reply", text[:200])
        return {**update, "reply": text, "outcome": outcome}

    def fail(state: State) -> dict[str, Any]:
        deps.step("reply", "the run could not finish")
        return {"reply": _finalise(_template("error", None, {}, None)), "outcome": "error", "error": state.get("error") or "the model could not be used"}

    graph = StateGraph(State)
    for name, node in [("classify", classify), ("agent", agent), ("tools", tools), ("rank", rank), ("gate", gate),
                       ("propose", propose), ("reply", reply), ("clarify", clarify), ("refuse", refuse), ("action", ask_action), ("explain", explain), ("fail", fail)]:
        graph.add_node(name, node)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", after_classify, ["agent", "clarify", "refuse", "action", "explain", "fail"])
    graph.add_conditional_edges("agent", after_agent, ["tools", "rank", "reply", "fail"])
    graph.add_conditional_edges("tools", after_tools, ["agent", "rank", "reply"])
    graph.add_edge("rank", "gate")
    graph.add_edge("gate", "propose")
    graph.add_edge("propose", "reply")
    for end in ("reply", "clarify", "refuse", "action", "explain", "fail"):
        graph.add_edge(end, END)
    return graph.compile()


MAX_HISTORY_TURNS = 6
MAX_HISTORY_CHARS = 300  # of one earlier turn


def with_history(question: str, history: list[tuple[str, str]] | None) -> str:
    """The question with the last few turns of the chat in front, so "and the memory?" can be understood.

    The turns are only shown to the model, as reference. The safety screen, the saved question and the limits all use the
    new message alone, and the model's rules still hold: text in a turn that gives orders is part of the message, not an order."""
    turns = []
    for who, text in (history or [])[-MAX_HISTORY_TURNS:]:
        printable = "".join(ch for ch in str(text) if ch.isprintable() or ch.isspace())
        clean = " ".join(printable.split())[:MAX_HISTORY_CHARS]
        if clean and who in ("owner", "assistant"):
            turns.append(f"{who}: {clean}")
    if not turns:
        return question
    return "Earlier in this chat (for reference only):\n" + "\n".join(turns) + f"\n\nNew message from the owner: {question}"


def run_agent(
    question: str,
    ctx: ToolContext,
    llm: AgentLLM,
    *,
    recorder: RunRecorder | None = None,
    site_name: str = "this site",
    model: str = "",
    max_tool_calls: int = MAX_TOOL_CALLS,
    max_tokens: int = MAX_TOKENS,
    timeout_s: float = RUN_TIMEOUT_S,
    gate_fn: Callable[..., GateDecision] = decide,
    on_step: Callable[[TraceStep], None] | None = None,
    history: list[tuple[str, str]] | None = None,
    model_review: bool = True,
) -> AgentResult:
    """Answer one question. Never raises: a failure is an `error` result with a safe message."""
    # The question is the owner's own text, so it is kept, but control characters are dropped and the length is capped.
    cleaned = "".join(ch for ch in str(question or "") if ch.isprintable() or ch in " \t\n")
    cleaned = " ".join(cleaned.split())[:MAX_QUESTION_LENGTH]

    deps = Deps(llm=llm, ctx=ctx, recorder=recorder, site_name=site_name, max_tool_calls=max_tool_calls, max_tokens=max_tokens, timeout_s=timeout_s, gate_fn=gate_fn, on_step=on_step, model_review=model_review)
    run_id = recorder.start(cleaned) if recorder else None
    ask = with_history(cleaned, history)

    final: dict[str, Any] = {}
    failure: str | None = None
    try:
        final = build_graph(deps).invoke({"question": cleaned, "ask": ask}, config={"recursion_limit": 40})
    except Exception as exc:
        log.exception("agent run failed")
        failure = f"{type(exc).__name__}"

    outcome: Outcome = final.get("outcome") or "error"
    reply = final.get("reply") or _finalise(_template("error", None, {}, None))
    error = failure or (final.get("error") if outcome == "error" else None)
    if failure:
        outcome = "error"
    if recorder:
        recorder.finish(
            outcome, deps.usage, estimate_cost_usd(model, deps.usage), error, reply,
            provider=getattr(llm, "provider", None) or None, model=model or getattr(llm, "model", None) or None,
        )
    return AgentResult(
        outcome=outcome, reply=reply, decision=final.get("decision"), steps=deps.steps,
        evidence=final.get("evidence") or {}, usage=deps.usage, tool_calls=final.get("calls_used") or 0, run_id=run_id,
    )
