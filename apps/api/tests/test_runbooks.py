"""The runbooks the collector learned: stored strictly, shown to the owner word for word, and asked for by NAME after an approval."""

import uuid
from pathlib import Path

import pytest
from app.action_text import describe, request_line
from app.agent.graph import run_agent
from app.agent.recorder import RunRecorder
from app.agent.schemas import Intent
from app.policy.store import load_site_context
from app.runbooks_store import clean_runbooks, load_runbooks, store_runbooks
from app.tools.base import ToolContext
from app.tools.registry import run_tool

from tests.fake_llm import ScriptedLLM
from tests.test_agent_propose import NOW, SITE, TENANT, ctx, make_db

REDEPLOY = ["stop if the folder has uncommitted changes", "git pull --ff-only", "docker compose up -d --build"]
GOOD = {
    "projects": [{"name": "shop", "folder": "shop", "owner": "deploy", "services": ["web", "db"], "git": {"branch": "main", "commit": "abc1234d", "dirty": False}}],
    "runbooks": [
        {"target": "app-shop", "kind": "app", "actions": ["redeploy", "rollback"], "project": "shop", "verify": ["shop-web-1", "shop-db-1"],
         "commands": {"redeploy": REDEPLOY, "rollback": ["git checkout --detach <the commit remembered in .git/watchdog-last-good>", "docker compose up -d --build"]}},
        {"target": "shop-web-1", "kind": "service", "actions": ["redeploy"], "project": "shop", "verify": [], "commands": {"redeploy": ["docker compose up -d --build web"]}},
    ],
}


# ---- the report

def test_a_well_formed_report_is_kept():
    record = clean_runbooks(GOOD)
    assert [r["target"] for r in record["runbooks"]] == ["app-shop", "shop-web-1"] and record["projects"][0]["git"]["commit"] == "abc1234d"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(runbooks=[]), lambda r: r.update(runbooks="x"), lambda r: r["runbooks"][0].update(target="bad name;rm"), lambda r: r["runbooks"][0].update(kind="shell"),
        lambda r: r["runbooks"][0].update(actions=["restart"]), lambda r: r["runbooks"][0].update(actions=[]), lambda r: r["runbooks"][0]["commands"].pop("rollback"),
        lambda r: r["runbooks"][0]["commands"].update(redeploy=[1]), lambda r: r["runbooks"][0].update(verify=["ok", "bad name"]), lambda r: r["runbooks"].append(dict(r["runbooks"][0])),
        lambda r: r["projects"][0].update(folder="/srv/shop"), lambda r: r["projects"][0].update(services=["a b"]), lambda r: r.update(runbooks=r["runbooks"] * 50),
    ],
)
def test_anything_not_exactly_right_stores_nothing(mutate):
    import copy

    bad = copy.deepcopy(GOOD)
    mutate(bad)
    assert clean_runbooks(bad) is None
    for odd in (None, "x", [], 5):
        assert clean_runbooks(odd) is None


def test_the_newest_report_replaces_the_old_one_and_the_site_comes_from_the_token():
    db = make_db()
    store_runbooks(db, TENANT, SITE, GOOD, NOW)
    store_runbooks(db, TENANT, SITE, {**GOOD, "runbooks": GOOD["runbooks"][1:]}, NOW)
    [row] = db.rows("site_runbooks")
    assert [r["target"] for r in row["runbooks"]] == ["shop-web-1"] and row["tenant_id"] == str(TENANT) and row["site_id"] == str(SITE)
    assert [r["target"] for r in load_runbooks(db, TENANT, SITE)] == ["shop-web-1"] and load_runbooks(db, uuid.uuid4(), SITE) == []


def test_a_long_or_odd_command_line_is_cut_and_cleaned():
    bad = {**GOOD, "runbooks": [{**GOOD["runbooks"][1], "commands": {"redeploy": ["x" * 1000 + " token=abcdefghijklmnop1234567890"]}}]}
    line = clean_runbooks(bad)["runbooks"][0]["commands"]["redeploy"][0]
    assert len(line) <= 240 and "abcdefghijklmnop1234567890" not in line


# ---- what may be asked for

def test_the_learned_names_can_be_asked_for_and_the_switches_still_decide():
    db = make_db(targets=("web",))
    store_runbooks(db, TENANT, SITE, GOOD, NOW)
    site = load_site_context(db, TENANT, SITE)
    assert set(site.allowed_targets) == {"web", "app-shop", "shop-web-1"} and site.deploys_enabled is False and site.actions_enabled is True
    assert load_site_context(make_db(targets=("web",)), TENANT, SITE).allowed_targets == ("web",)  # nothing learned: only the typed list


# ---- asking in chat

def ask(db, question, **intent):
    llm = ScriptedLLM(intent=Intent(kind="action", reason="asks for an action", **intent), reply="I asked for your approval.")
    return run_agent(question, ctx(db), llm, recorder=RunRecorder(db, TENANT, SITE), site_name="Acme"), llm


def learned_db(deploys=True):
    db = make_db(targets=("web",))
    db.rows("sites")[0]["settings"]["deploys_enabled"] = deploys
    store_runbooks(db, TENANT, SITE, GOOD, NOW)
    return db


def test_redeploy_the_whole_app_asks_for_the_app_runbook_and_shows_the_exact_commands():
    db = learned_db()
    result, _ = ask(db, "redeploy the whole app", action="redeploy")
    [command] = db.rows("commands")
    assert (command["action"], command["target"], command["status"]) == ("redeploy", "app-shop", "pending")  # pending: nothing runs
    assert result.outcome == "action_proposed"
    assert "Redeploy the whole app (shop)" in result.reply and "git pull --ff-only; docker compose up -d --build" in result.reply
    assert "as the owner of the project folder" in result.reply and "Nothing runs unless you approve" in result.reply


def test_roll_back_with_no_target_means_the_single_learned_app_and_roman_urdu_works_too():
    for words in ("rollback karo", "poori app ko rollback kar do"):
        db = learned_db()
        result, _ = ask(db, words, action="rollback")
        assert [(c["action"], c["target"]) for c in db.rows("commands")] == [("rollback", "app-shop")], words
        assert "git checkout --detach" in result.reply


def test_a_named_service_still_goes_to_that_service():
    db = learned_db()
    ask(db, "redeploy the web service", action="redeploy", target="shop-web-1")
    assert [(c["action"], c["target"]) for c in db.rows("commands")] == [("redeploy", "shop-web-1")]


def test_two_apps_are_never_guessed_between():
    db = learned_db()
    second = {**GOOD["runbooks"][0], "target": "app-blog", "project": "blog"}
    store_runbooks(db, TENANT, SITE, {**GOOD, "runbooks": [*GOOD["runbooks"], second]}, NOW)
    result, _ = ask(db, "redeploy the whole app", action="redeploy")
    assert db.rows("commands") == [] and "Several apps were found" in result.reply and "app-shop" in result.reply and "app-blog" in result.reply


def test_with_the_deploy_switch_off_nothing_is_asked_and_the_owner_is_told():
    db = learned_db(deploys=False)
    result, _ = ask(db, "redeploy the whole app", action="redeploy")
    assert db.rows("commands") == [] and result.outcome == "answered"


def test_a_restart_is_never_turned_into_an_app_runbook():
    db = learned_db()
    ask(db, "restart web", action="restart_container", target="web")
    assert [(c["action"], c["target"]) for c in db.rows("commands")] == [("restart_container", "web")]


def test_the_request_words_name_the_app_and_say_what_runs():
    assert describe("redeploy", "app-shop") == "Redeploy the whole app (shop)" and describe("rollback", "app-shop") == "Roll back the whole app (shop)"
    line = request_line("redeploy", "app-shop", "1f2e3d4c-5b6a-7980-a1b2-c3d4e5f60718", ["git pull --ff-only", "docker compose up -d --build"])
    assert "it runs, on your server and as the owner of the project folder: git pull --ff-only; docker compose up -d --build" in line


# ---- the tool and the migration

def test_the_runbooks_tool_lists_what_was_learned_and_says_what_to_do_when_nothing_was():
    db = learned_db()
    done = run_tool(ToolContext(db=db, tenant_id=TENANT, site_id=SITE, now=NOW), "get_runbooks", {})
    assert done.ok and done.data["learned"] is True and [r["target"] for r in done.data["runbooks"]] == ["app-shop", "shop-web-1"]
    assert done.data["runbooks"][0]["commands"]["redeploy"] == REDEPLOY and "approval" in done.data["rule"]
    empty = run_tool(ToolContext(db=make_db(), tenant_id=TENANT, site_id=SITE, now=NOW), "get_runbooks", {})
    assert empty.data["learned"] is False and "WD_RUNBOOKS=1" in empty.data["note"]


def test_the_migration_has_the_table_with_row_level_security():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0042_site_runbooks.sql").read_text(encoding="utf-8")
    for needle in ("create table public.site_runbooks", "enable row level security", "private.user_tenant_ids()"):
        assert needle in sql
