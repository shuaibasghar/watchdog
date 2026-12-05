"""The words for an action request: what it is and exactly what it would run. Plain text only, no decisions.

Kept apart from `owner_commands` on purpose: the agent may SAY what it asked for, but it must never import the code that approves
or rejects (a test checks that the agent modules do not).
"""

CODE_LENGTH = 6

_ACTIONS = {
    "restart_container": "Restart the container {target}",
    "restart_pm2_process": "Restart the process {target}",
    "redeploy": "Redeploy {target}",
    "rollback": "Roll back {target}",
    "stop_container": "Stop the container {target}",
    "start_container": "Start the container {target}",
    "stop_pm2_process": "Stop the process {target}",
    "start_pm2_process": "Start the process {target}",
}


MAX_SHOWN_COMMAND = 600
MAX_SHOWN_CHANGE = 700


def _short(text: str, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit] + f"... ({len(text)} characters in all)"


def describe(action: str, target: str, params: dict | None = None) -> str:
    params = params or {}
    if action == "run_command":
        return "Run a command on the server"
    if action == "write_file":
        return f"Change the file {params.get('path') or target}"
    if target.startswith("app-") and action in ("redeploy", "rollback"):
        return f"{'Redeploy' if action == 'redeploy' else 'Roll back'} the whole app ({target[4:]})"
    return _ACTIONS.get(action, f"{action} {target}").format(target=target)


def code_of(command_id: str) -> str:
    return command_id.replace("-", "")[:CODE_LENGTH]


def runs(action: str, target: str, params: dict | None = None) -> str:
    """What the collector would run on the server for this action, said exactly, so the owner knows what they are approving."""
    params = params or {}
    if action == "run_command":
        return f"it runs this as root on your server: `{_short(params.get('command', ''), MAX_SHOWN_COMMAND)}`"
    if action == "write_file":
        path = params.get("path") or target
        if "old" in params:
            return (
                f"it changes {path} (a copy of the old file is kept as {path}.watchdog-bak): it replaces\n"
                f"`{_short(params.get('old', ''), MAX_SHOWN_CHANGE)}`\nwith\n`{_short(params.get('new', ''), MAX_SHOWN_CHANGE)}`"
            )
        return f"it writes {path} with this content (a copy of the old file is kept as {path}.watchdog-bak):\n`{_short(params.get('content', ''), MAX_SHOWN_CHANGE)}`"
    return {
        "restart_container": f"it runs `docker restart {target}`: the container stops and starts again, so the site may be unreachable for a few seconds",
        "restart_pm2_process": f"it runs `pm2 restart {target}`: the process stops and starts again, so the site may be unreachable for a few seconds",
        "redeploy": f"it runs the redeploy command that you wrote in the collector's deploy file for {target}; it can change what the site serves and may take minutes",
        "rollback": f"it runs the rollback command from the collector's deploy file for {target}, going back to the previous version; it may take minutes",
        "stop_container": f"it runs `docker stop {target}`: the container stops and STAYS stopped until it is started again; whatever it serves is down meanwhile",
        "start_container": f"it runs `docker start {target}`: the stopped container starts again with its existing settings",
        "stop_pm2_process": f"it runs `pm2 stop {target}`: the process stops and STAYS stopped until it is started again; whatever it serves is down meanwhile",
        "start_pm2_process": f"it runs `pm2 start {target}`: the stopped process starts again with its saved settings",
    }.get(action, f"it runs {action} on {target}")


def request_line(action: str, target: str, command_id: str, commands: list[str] | None = None, params: dict | None = None) -> str:
    """The sentence that states the request itself, added by code to an answer (never left to the model's wording).

    `commands`: for a runbook the collector learned, the commands it will run, in words (written by the collector's own templates)."""
    what = (
        f"it runs, on your server and as the owner of the project folder: {'; '.join(commands)}"
        if commands else runs(action, target, params)
    )
    code = code_of(command_id)
    return (
        f"Request {code} (waiting for you): {describe(action, target, params)}. If you approve, {what}.\n"
        f"Nothing runs unless you approve. Reply: approve {code}  or  reject {code}"
    )
