import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app.policy.check import (
    ACTIONS,
    ActionRequest,
    Limits,
    PastCommand,
    SiteContext,
    check_action,
)
from app.policy.store import (
    check_for_site,
    load_past_commands,
    load_site_context,
    site_context_from_row,
)

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, OTHER_TENANT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def site(**over):
    base = dict(status="active", runtime="docker", actions_enabled=True, allowed_targets=("web", "worker"))
    return SiteContext(**{**base, **over})


def ask(action="restart_container", target="web", past=(), ctx=None, **kwargs):
    return check_action(ActionRequest(action, target, **kwargs), ctx or site(), list(past), NOW)


def past(action="restart_container", target="web", status="done", minutes_ago=1):
    return PastCommand(action, target, status, NOW - timedelta(minutes=minutes_ago))


def test_a_normal_request_is_allowed_but_still_needs_the_owner():
    decision = ask()
    assert decision.allowed and decision.code == "ok" and "approval" in decision.message


@pytest.mark.parametrize("action", ["delete_server", "rm", "RESTART_CONTAINER", "restart-container", "", "shell", "exec", None, 5])
def test_only_the_four_known_actions_exist(action):
    decision = ask(action=action)
    assert not decision.allowed and decision.code == "action_not_allowed"


def test_the_allowlist_is_exactly_these():
    assert set(ACTIONS) == {
        "restart_container", "restart_pm2_process", "redeploy", "rollback", "stop_container", "start_container", "stop_pm2_process", "start_pm2_process",
        "run_command", "write_file",
    }


@pytest.mark.parametrize("action", ["stop_container", "start_container"])
def test_stop_and_start_work_on_any_container_and_still_need_the_switch(action):
    assert ask(action=action).allowed and ask(action=action, target="db").allowed
    assert ask(action=action, ctx=site(actions_enabled=False)).code == "actions_off"
    assert ask(action=action.replace("container", "pm2_process")).code == "wrong_runtime"


# ---- full control: any command or file change, with exactly the right params

def test_a_command_is_allowed_with_its_text_and_needs_no_list():
    assert ask(action="run_command", target="cmd-1a2b3c4d5e", params={"command": "df -h"}, ctx=site(allowed_targets=())).allowed


@pytest.mark.parametrize("params", [{}, {"command": ""}, {"command": "  "}, {"command": "x" * 4001}, {"command": "ls", "x": 1}, {"command": 5}])
def test_a_command_with_bad_params_is_refused(params):
    assert ask(action="run_command", target="cmd-1", params=params).code == "bad_params"


def test_a_file_change_needs_a_full_path_and_one_kind_of_change():
    good = [{"path": "/srv/app/a.py", "old": "a", "new": "b"}, {"path": "/srv/app/a.py", "content": ""}]
    for params in good:
        assert ask(action="write_file", target="file-1", params=params).allowed
    bad = [{"path": "a.py", "content": "x"}, {"path": "/a", "old": "a"}, {"path": "/a", "old": "a", "new": "a"}, {"path": "/a", "content": "x", "old": "a", "new": "b"}, {"content": "x"}]
    for params in bad:
        assert ask(action="write_file", target="file-1", params=params).code == "bad_params"


def test_commands_are_not_held_to_the_cooldown_or_the_daily_number():
    runs = [past(action="run_command", target=f"cmd-{i}", minutes_ago=1) for i in range(10)]
    assert ask(action="run_command", target="cmd-new", params={"command": "uptime"}, past=runs).allowed
    # The same command waiting already is still a duplicate.
    waiting = [past(action="run_command", target="cmd-new", status="pending")]
    assert ask(action="run_command", target="cmd-new", params={"command": "uptime"}, past=waiting).code == "duplicate_pending"


def test_the_target_of_a_free_request_is_made_from_what_it_does():
    from app.policy.check import free_target

    assert free_target("run_command", {"command": "ls"}) == free_target("run_command", {"command": "ls"})
    assert free_target("run_command", {"command": "ls"}) != free_target("run_command", {"command": "ls -la"})
    assert free_target("write_file", {"path": "/a", "content": "x"}).startswith("file-")


@pytest.mark.parametrize("status", ["pending_verification", "suspended", ""])
def test_an_unverified_site_gets_no_actions(status):
    assert ask(ctx=site(status=status)).code == "site_not_active"


def test_actions_are_off_until_the_owner_turns_them_on():
    assert ask(ctx=site(actions_enabled=False)).code == "actions_off"


def test_a_docker_action_is_refused_on_a_pm2_site_and_the_other_way_round():
    assert ask(action="restart_container", ctx=site(runtime="pm2")).code == "wrong_runtime"
    assert ask(action="restart_pm2_process", ctx=site(runtime="docker")).code == "wrong_runtime"
    assert ask(action="restart_pm2_process", ctx=site(runtime="pm2")).allowed
    # Redeploy and rollback work on either.
    deploys = site(runtime="pm2", deploys_enabled=True)
    assert ask(action="redeploy", ctx=deploys).allowed and ask(action="rollback", ctx=site(deploys_enabled=True)).allowed


@pytest.mark.parametrize("params", [{"force": True}, {"flags": "-rf"}, {"path": "/etc"}, {"x": None}])
def test_actions_take_no_parameters(params):
    assert ask(params=params).code == "unexpected_params"


@pytest.mark.parametrize(
    "target",
    ["", " ", "web ", " web", "-rf", "--all", "../web", "web/../db", "/etc/passwd", "web;reboot", "web && id", "$(id)", "`id`",
     "web\n", "web\x00", "we b", "wëb", "a" * 64, "web|cat", None, 7, ["web"]],
)
def test_a_target_that_is_not_a_plain_name_is_refused_before_anything_else(target):
    assert ask(target=target, ctx=site(allowed_targets=("web", "-rf", "../web", "we b"))).code == "bad_target"


def test_there_is_no_allowed_list_any_plain_name_can_be_asked_for():
    for target in ("db", "web2", "Web", "worker"):
        assert ask(target=target).allowed
    assert ask(ctx=site(allowed_targets=())).allowed


def test_a_request_already_waiting_is_a_duplicate():
    assert ask(past=[past(status="pending")]).code == "duplicate_pending"
    # A different target or action is a different request.
    assert ask(target="worker", past=[past(status="pending")]).allowed
    assert ask(action="redeploy", ctx=site(deploys_enabled=True), past=[past(status="pending")]).allowed


def test_an_action_that_is_running_cannot_be_asked_for_again():
    for status in ("approved", "running"):
        assert ask(past=[past(status=status, minutes_ago=30)]).code == "already_in_progress"


def test_cooldown_after_an_action_finished():
    assert ask(past=[past(status="done", minutes_ago=9)]).code == "cooldown"
    assert ask(past=[past(status="failed", minutes_ago=9)]).code == "cooldown"
    assert ask(past=[past(status="done", minutes_ago=11)]).allowed
    # Rejected and expired requests never ran, so they start no cooldown.
    assert ask(past=[past(status="rejected", minutes_ago=1), past(status="expired", minutes_ago=1)]).allowed


def test_cooldown_is_per_action_and_target():
    assert ask(target="worker", past=[past(target="web", minutes_ago=1)]).allowed
    assert ask(action="redeploy", ctx=site(deploys_enabled=True), past=[past(minutes_ago=1)]).allowed


def test_there_is_no_daily_limit_by_default():
    runs = [past(target=f"t{i}", minutes_ago=30 * i) for i in range(1, 40)]
    assert ask(target="web", past=runs).allowed


def test_a_daily_limit_can_still_be_set_and_counts_only_the_last_24_hours():
    limits = Limits(max_per_day=5)
    runs = [past(target=t, minutes_ago=60 * i) for i, t in enumerate(["a", "b", "c", "d", "e"], start=1)]
    assert check_action(ActionRequest("restart_container", "web"), site(), runs, NOW, limits).code == "daily_limit"
    old = [past(target="x", minutes_ago=60 * 25 + i) for i in range(10)]
    assert check_action(ActionRequest("restart_container", "web"), site(), old, NOW, limits).allowed


def test_the_daily_limit_counts_only_actions_that_ran():
    waiting = [past(status=s, minutes_ago=60) for s in ("pending", "rejected", "expired")] * 3
    assert check_action(ActionRequest("restart_container", "worker"), site(), waiting, NOW, Limits(max_per_day=5)).allowed


def test_limits_can_be_changed():
    decision = check_action(ActionRequest("restart_container", "web"), site(), [past(minutes_ago=3)], NOW, Limits(cooldown=timedelta(minutes=2)))
    assert decision.allowed


def test_the_first_refusal_wins_so_the_reason_is_the_most_basic_one():
    # Wrong action AND site off AND bad target: the action is reported.
    assert ask(action="nope", target="-rf", ctx=site(actions_enabled=False, status="suspended")).code == "action_not_allowed"
    assert ask(target="-rf", ctx=site(actions_enabled=False)).code == "actions_off"


# ---- loading the facts from the database

def test_actions_are_on_unless_the_owner_turned_them_off():
    for value in ("true", 1, "yes", None, [], {}, True):
        assert site_context_from_row({"status": "active", "settings": {"actions_enabled": value}}).actions_enabled is True
    assert site_context_from_row({"status": "active", "settings": {}}).actions_enabled is True
    assert site_context_from_row({"status": "active", "settings": {"actions_enabled": False}}).actions_enabled is False


def test_site_settings_are_read_defensively():
    ctx = site_context_from_row({"status": "active", "settings": {"runtime": "pm2", "containers": ["a", 3, None], "processes": ["p"]}})
    assert ctx.runtime == "pm2" and ctx.allowed_targets == ("a", "p")
    for bad in (None, [], "x", 5):
        ctx = site_context_from_row({"status": "active", "settings": bad})
        assert ctx.runtime == "docker" and ctx.allowed_targets == () and ctx.actions_enabled is True
    assert site_context_from_row({}).status == ""


def db_with_site(**settings):
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "status": "active", "settings": {"actions_enabled": True, "containers": ["web"], **settings}})
    return db


def test_another_accounts_site_looks_like_it_does_not_exist():
    db = db_with_site()
    assert load_site_context(db, OTHER_TENANT, SITE) is None
    decision = check_for_site(db, OTHER_TENANT, SITE, ActionRequest("restart_container", "web"), NOW)
    assert not decision.allowed and decision.code == "site_not_found"


def test_check_for_site_allows_a_good_request_and_uses_recent_commands():
    db = db_with_site()
    assert check_for_site(db, TENANT, SITE, ActionRequest("restart_container", "web"), NOW).allowed

    db.rows("commands").append(
        {"tenant_id": str(TENANT), "site_id": str(SITE), "action": "restart_container", "target": "web", "status": "done",
         "requested_at": (NOW - timedelta(minutes=30)).isoformat(), "approved_at": (NOW - timedelta(minutes=29)).isoformat(),
         "finished_at": (NOW - timedelta(minutes=2)).isoformat()}
    )
    # The finish time (2 minutes ago) is what counts for the cooldown, not the request time (30 minutes ago).
    assert check_for_site(db, TENANT, SITE, ActionRequest("restart_container", "web"), NOW).code == "cooldown"


def test_old_and_other_sites_commands_are_not_loaded():
    db = db_with_site()
    base = {"tenant_id": str(TENANT), "action": "restart_container", "target": "web", "status": "done", "approved_at": None, "finished_at": None}
    db.rows("commands").append({**base, "site_id": str(SITE), "requested_at": (NOW - timedelta(hours=25)).isoformat()})
    db.rows("commands").append({**base, "site_id": str(uuid.uuid4()), "requested_at": (NOW - timedelta(minutes=1)).isoformat()})
    assert load_past_commands(db, TENANT, SITE, NOW) == []
