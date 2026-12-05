"""The two tools that ASK for something to be done: a command on the server, or a change to a file.

They never run anything. Each makes a `pending` request (the same one a restart makes): it is shown to the owner word for word, with
its code, and only the owner's "approve CODE" sends it to the collector, which then runs it as root. The policy check still runs.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import audit
from app.action_text import code_of, runs
from app.commands_core import CommandError, Denied, create_command
from app.policy.check import MAX_COMMAND, MAX_FILE_CONTENT, MAX_PATH, ActionRequest, free_target
from app.tools.base import ToolContext, ToolError


class CommandRequestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(min_length=1, max_length=MAX_COMMAND, description="The exact shell command to run on the server as root, e.g. `df -h` or `cd /srv/app && git pull`.")
    reason: str = Field("", max_length=300, description="Why, in one short sentence the owner will read.")


class FileChangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=2, max_length=MAX_PATH, description="Full path of the file on the server, starting with /. Get it from read_code or app_manifests first.")
    old: str | None = Field(None, max_length=MAX_FILE_CONTENT, description="The exact text to replace (it must appear exactly once in the file). Use with new.")
    new: str | None = Field(None, max_length=MAX_FILE_CONTENT, description="The text that replaces old.")
    content: str | None = Field(None, max_length=MAX_FILE_CONTENT, description="Instead of old/new: the whole new content of the file (creates it if missing).")
    reason: str = Field("", max_length=300, description="Why, in one short sentence the owner will read.")

    @model_validator(mode="after")
    def one_way(self) -> "FileChangeArgs":
        if (self.content is None) == (self.old is None or self.new is None):
            raise ValueError("give either old and new, or content")
        return self


def _ask(ctx: ToolContext, action: str, params: dict[str, Any], reason: str) -> tuple[dict[str, Any], str]:
    target = free_target(action, params)
    try:
        command = create_command(
            ctx.db, ctx.tenant_id, ctx.site_id, ActionRequest(action, target, params),
            requested_by="agent", actor=audit.AGENT, reason=reason or "asked in chat", run_id=ctx.run_id, now=ctx.now,
        )
    except Denied as exc:
        raise ToolError(exc.decision.code, exc.message) from exc
    except CommandError as exc:
        raise ToolError("error", exc.message) from exc
    code = code_of(command["id"])
    return (
        {
            "requested": True, "code": code, "if_approved": runs(action, target, params),
            "note": f"Nothing has run. The request is sent to the owner with its code; it runs only after they reply 'approve {code}'. "
                    "Tell the owner what it does and that it waits for their approval. Do not say it was done.",
        },
        f"asked the owner to approve request {code}",
    )


def request_command(ctx: ToolContext, args: CommandRequestArgs) -> tuple[dict[str, Any], str]:
    return _ask(ctx, "run_command", {"command": args.command}, args.reason)


def request_file_change(ctx: ToolContext, args: FileChangeArgs) -> tuple[dict[str, Any], str]:
    params: dict[str, Any] = {"path": args.path}
    params.update({"content": args.content} if args.content is not None else {"old": args.old, "new": args.new})
    return _ask(ctx, "write_file", params, args.reason)
