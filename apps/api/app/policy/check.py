"""The policy check: may this action be asked for, on this site, right now?

Plain code, no model. It runs when an action is proposed, again when the owner approves it, and the
collector checks its own allowlist a third time before running anything (docs/CONTEXT.md rule 1).
The model never decides whether an action is allowed; it can only ask, and this function answers.

An action needs a known name, a verified site whose owner has not switched actions off, a plain target name
(any container or process: there is no allowed list), and it must not be a repeat of something that was
just asked for or just ran. Whatever passes still runs only after the owner approves it.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

# The only actions that exist. Adding one needs a code change here, a database migration for the
# check on commands.action, and a matching executor in the collector.
ACTIONS: dict[str, str | None] = {
    # name: the runtime it works on (None: any)
    "restart_container": "docker",
    "restart_pm2_process": "pm2",
    "redeploy": None,
    "rollback": None,
    # Only ever asked for when the owner asks in chat (never after a diagnosis): same allowed list, label and approval as a restart.
    "stop_container": "docker",
    "start_container": "docker",
    "stop_pm2_process": "pm2",
    "start_pm2_process": "pm2",
    # Full control, still only after the owner's approval: any shell command (run as root by the collector), and a change to a file.
    "run_command": None,
    "write_file": None,
}

# The two free-form actions carry what they do in `params` (shown word for word to the owner before approval); their target is a
# short name made from it (cmd-1a2b3c4d), so the same command cannot wait twice. They are not held to the cooldown or the daily number.
FREE_ACTIONS = frozenset({"run_command", "write_file"})
MAX_COMMAND = 4000
MAX_FILE_CONTENT = 200_000
MAX_PATH = 500

# Each action and the runtime twin of it, so "stop the backend" means the right one for the site.
RUNTIME_TWINS = {
    "restart_container": "restart_pm2_process", "restart_pm2_process": "restart_container",
    "stop_container": "stop_pm2_process", "stop_pm2_process": "stop_container",
    "start_container": "start_pm2_process", "start_pm2_process": "start_container",
}

# A redeploy or a rollback runs the owner's own deploy command on the server and can change what the site serves, so
# it is held to more than a restart: its own switch (`deploys_enabled`, off by default), a longer wait before it is
# asked for again, a smaller daily number, and nothing else may touch the target while it runs.
DEPLOY_ACTIONS = frozenset({"redeploy", "rollback"})

# Docker container names and PM2 process names: letters, digits, underscore, dot and dash. It must
# start with a letter or digit, so a target can never look like a command line option ("-rf") or
# contain a path, a space or a shell character.
TARGET_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")

# Waiting for the owner.
WAITING = "pending"
# Released to the collector but not finished.
IN_PROGRESS = {"approved", "running"}
# Finished, successfully or not.
FINISHED = {"done", "failed"}
# Every status that means the action ran or was released to run. Used for the daily limit.
EXECUTED_STATUSES = IN_PROGRESS | FINISHED


@dataclass(frozen=True)
class Limits:
    # The same action on the same target is not asked for again this soon after it ran.
    cooldown: timedelta = timedelta(minutes=10)
    # A redeploy or a rollback has no waiting time (the owner asked for it off on 2026-12-06): while one is approved or running,
    # the same request gets "already running" and anything else on the target gets "wait until it has finished" (below).
    deploy_cooldown: timedelta = timedelta(0)
    # Per site, over 24 hours. 0 = no limit (the owner asked for it off: every action still needs their approval, and the
    # cooldown above still stops the same action on the same target being repeated in a loop).
    max_per_day: int = 0
    # Redeploys and rollbacks that ran or were released in 24 hours. 0 = no limit (off since 2026-12-06).
    max_deploys_per_day: int = 0


@dataclass(frozen=True)
class ActionRequest:
    action: str
    target: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SiteContext:
    status: str  # pending_verification, active or suspended
    runtime: str  # docker or pm2
    actions_enabled: bool
    allowed_targets: tuple[str, ...]
    # The owner's second switch, for redeploy and rollback only. Off unless the owner turned it on.
    deploys_enabled: bool = False


@dataclass(frozen=True)
class PastCommand:
    action: str
    target: str
    status: str
    at: datetime  # when it was asked for or last changed, whichever is later


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str
    message: str


def _no(code: str, message: str) -> PolicyDecision:
    return PolicyDecision(False, code, message)


def free_params_problem(action: str, params: Any) -> str | None:
    """What is wrong with the params of run_command or write_file, or None when they are fine."""
    if not isinstance(params, dict):
        return "The parameters must be an object."
    if action == "run_command":
        command = params.get("command")
        if set(params) != {"command"} or not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND or "\x00" in command:
            return f"run_command needs exactly one parameter, command: a text of 1 to {MAX_COMMAND} characters."
        return None
    path = params.get("path")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > MAX_PATH or "\x00" in path or "\n" in path:
        return "write_file needs path: a full path on the server, starting with /."
    keys = set(params) - {"path"}
    if keys == {"content"}:
        content = params["content"]
        if isinstance(content, str) and len(content) <= MAX_FILE_CONTENT and "\x00" not in content:
            return None
    elif keys == {"old", "new"}:
        old, new = params["old"], params["new"]
        if isinstance(old, str) and isinstance(new, str) and old and old != new and len(old) + len(new) <= MAX_FILE_CONTENT and "\x00" not in old + new:
            return None
    return "write_file needs either content (the whole new file) or old and new (a piece of text and what replaces it)."


def free_target(action: str, params: dict[str, Any]) -> str:
    """The short name of a free-form request, made from what it does: the same command or change gets the same name."""
    import hashlib
    import json

    digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    return f"{'cmd' if action == 'run_command' else 'file'}-{digest}"


def check_action(
    request: ActionRequest,
    site: SiteContext,
    past: list[PastCommand],
    now: datetime,
    limits: Limits = Limits(),
) -> PolicyDecision:
    """Allow or refuse, with a code for the audit log and a message a person can read. First refusal wins."""
    if not isinstance(request.action, str) or request.action not in ACTIONS:
        return _no("action_not_allowed", "That action is not on the allowed list.")
    if site.status != "active":
        return _no("site_not_active", "The site is not verified, so no action can be taken on it.")
    if not site.actions_enabled:
        return _no("actions_off", "Actions are switched off for this site. The owner has to turn them on first.")

    is_deploy = request.action in DEPLOY_ACTIONS
    if is_deploy and not site.deploys_enabled:
        return _no("deploys_off", "Redeploy and rollback are switched off for this site. The owner has to turn them on first.")

    needed_runtime = ACTIONS[request.action]
    if needed_runtime is not None and site.runtime != needed_runtime:
        return _no("wrong_runtime", f"{request.action} works on {needed_runtime} sites, and this site runs on {site.runtime}.")

    is_free = request.action in FREE_ACTIONS
    if is_free:
        problem = free_params_problem(request.action, request.params)
        if problem:
            return _no("bad_params", problem)
    elif request.params:
        # The named actions take no extra settings: what they run is fixed by their name and target.
        return _no("unexpected_params", "This action takes no extra parameters.")

    target = request.target
    if not isinstance(target, str) or not TARGET_PATTERN.fullmatch(target):
        return _no("bad_target", "The target is not a valid container or process name.")
    # No allowed list any more: any container or process on the server may be named. The owner's approval decides.

    # While a deploy runs on a target, nothing else may touch it; and a deploy does not start while something else runs on it.
    on_target = [c for c in past if c.target == target and c.status in IN_PROGRESS]
    if any(c.action in DEPLOY_ACTIONS and c.action != request.action for c in on_target) or (
        is_deploy and any(c.action != request.action for c in on_target)
    ):
        return _no("target_busy", f"Another action is running on {target}. Wait until it has finished.")

    same = [c for c in past if c.action == request.action and c.target == target]
    if any(c.status == WAITING for c in same):
        return _no("duplicate_pending", "The same request is already waiting for approval.")
    if any(c.status in IN_PROGRESS for c in same):
        return _no("already_in_progress", "The same action is already running.")
    if is_free:
        return PolicyDecision(True, "ok", "Allowed. It still needs the owner's approval.")
    wait = limits.deploy_cooldown if is_deploy else limits.cooldown
    if any(c.status in FINISHED and now - c.at < wait for c in same):
        minutes = int(wait.total_seconds() // 60)
        return _no("cooldown", f"The same action ran in the last {minutes} minutes. Wait before asking again.")

    today = [c for c in past if c.status in EXECUTED_STATUSES and now - c.at < timedelta(hours=24)]
    if limits.max_per_day and len(today) >= limits.max_per_day:
        return _no("daily_limit", f"{limits.max_per_day} actions already ran on this site in the last 24 hours.")
    if is_deploy and limits.max_deploys_per_day and sum(1 for c in today if c.action in DEPLOY_ACTIONS) >= limits.max_deploys_per_day:
        return _no("daily_deploy_limit", f"{limits.max_deploys_per_day} redeploys or rollbacks already ran on this site in the last 24 hours.")

    return PolicyDecision(True, "ok", "Allowed. It still needs the owner's approval.")
