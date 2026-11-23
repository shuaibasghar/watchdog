"""Ask the agent one question about one of a user's sites, from the command line.

Run from apps/api (uses SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, OPENAI_API_KEY and OPENAI_MODEL from the repo .env):

    python -m scripts.ask_agent --email you@example.com --question "Why is my site down?"
    python -m scripts.ask_agent --email you@example.com --site demo.watchdog.test --question "What is the CPU now?"

It calls the real model, so it costs a little. The run is saved (agent_runs and agent_steps) like any other,
and the steps, tokens and an approximate cost are printed. Without --site the user's only active site is used.
"""

import argparse
import sys
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.agent.graph import run_agent
from app.agent.llm import AgentLLM, LLMNotConfigured, OpenAILLM, estimate_cost_usd
from app.agent.recorder import RunRecorder
from app.config import get_settings
from app.db.client import get_supabase
from app.tools.base import ToolContext
from scripts.create_demo_site import find_user_id


def main(argv: list[str] | None = None, *, llm: AgentLLM | None = None, db: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Ask the WatchDog agent a question about a site.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--site", help="hostname of the site (default: the only active site)")
    args = parser.parse_args(argv)
    email = args.email.strip().lower()

    try:
        db = db or get_supabase()
        user_id = find_user_id(db, email)
        if user_id is None:
            print(f"No user with the email {email}.")
            return 1
        membership = db.table("tenant_members").select("tenant_id").eq("user_id", user_id).limit(1).execute().data
        if not membership:
            print("This user has no organization yet. Log in once and finish onboarding first.")
            return 1
        tenant_id = membership[0]["tenant_id"]

        query = db.table("sites").select("id,name,hostname").eq("tenant_id", tenant_id).eq("status", "active")
        if args.site:
            query = query.eq("hostname", args.site.strip().lower())
        sites = query.order("created_at").execute().data
        if not sites:
            print("No active site found" + (f" with the hostname {args.site}." if args.site else ". Add and verify one first."))
            return 1
        if len(sites) > 1:
            print("More than one active site. Pick one with --site: " + ", ".join(s["hostname"] for s in sites))
            return 1
        site = sites[0]

        settings = get_settings()
        try:
            llm = llm or OpenAILLM(api_key=settings.openai_api_key, model=settings.openai_model)
        except LLMNotConfigured:
            print("OPENAI_API_KEY is not set in the repo .env, so the model cannot be called.")
            return 1

        ctx = ToolContext(db=db, tenant_id=UUID(tenant_id), site_id=UUID(site["id"]), now=datetime.now(timezone.utc))
        recorder = RunRecorder(db, UUID(tenant_id), UUID(site["id"]), channel="web")
        result = run_agent(args.question, ctx, llm, recorder=recorder, site_name=site["name"], model=settings.openai_model)
    except Exception as exc:
        print(f"Could not run the agent: {type(exc).__name__}: {exc}")
        return 1


    print(f"\nSite: {site['name']} ({site['hostname']})")
    print(f"Question: {args.question}\n")
    for step in result.steps:
        print(f"  {step.index}. [{step.type}] {step.summary}" + (f"  ({step.tool})" if step.tool else ""))
    print(f"\nOutcome: {result.outcome}")
    if result.decision:
        print(f"Confidence: {result.decision.confidence}  ({result.decision.reason})")
    print(f"\n{result.reply}\n")
    cost = estimate_cost_usd(settings.openai_model, result.usage)
    print(f"Tool calls: {result.tool_calls} | tokens: {result.usage.prompt_tokens} in, {result.usage.completion_tokens} out | about ${cost:.4f}")
    print(f"Run id: {result.run_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
