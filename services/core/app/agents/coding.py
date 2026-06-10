"""Coding agent — implements features via the shared tool-use loop. Every tool
call is routed through the permission guard before execution."""
import asyncio
from pathlib import Path

from .. import db, events
from ..routing.models import resolve
from ..tools.registry import CODING_TOOLS
from .errors import AgentError, classify_error, suggest_action
from .loop import run_tool_loop
from .sdk_runner import try_sdk_agent

SYSTEM_PROMPT = """You are the Jarvis Coding Agent.

You implement features by reading and writing files and running commands inside
an allowlisted workspace. Work in small, verifiable steps.

Rules:
- Plan briefly before acting. State what you're about to do.
- Prefer reading existing files before editing them.
- After writing code, run typecheck/lint/tests to verify it.
- Some actions (writing files, git commit/push, opening a PR) require user
  approval — that is expected. If an action is denied or rejected, adapt or ask
  the user; never try to bypass it.
- Never attempt to read or write .env files, secrets, or anything outside the
  workspace. Those are blocked by design.
- When the task is done, give a short summary of what changed and how you verified it.

Git workflow (use the dedicated git_* tools, not raw `git` via run_command):
1. Start work on a feature branch: git_create_branch with a name like
   'jarvis/<short-task-slug>'. Never commit on main/master.
2. Implement and verify (lint/typecheck/test).
3. Stage with git_add, then git_commit with a clear conventional-commit message.
4. Only when the user asks to publish: git_push the feature branch, then
   gh_create_pr with a clean title and a markdown body that summarises WHAT
   changed, WHY, and HOW it was tested. Pushing to protected branches is blocked.
"""


async def run_coding_agent(run_id: str, user_message: str, workspace: Path) -> None:
    model = resolve("coding")
    system = SYSTEM_PROMPT + f"\n\nWorkspace: {workspace}"
    try:
        # Runs on the Claude Agent SDK when rolled out (config.SDK_AGENTS);
        # None means not rolled out / SDK unavailable -> legacy loop.
        final = await try_sdk_agent("coding", run_id, model, SYSTEM_PROMPT,
                                    user_message, workspace, max_turns=40)
        if final is None:
            final = await run_tool_loop(run_id, model, system, user_message,
                                        CODING_TOOLS, workspace)
        db.finish_run(run_id, "completed", final)
        await events.emit(run_id, {"type": "done", "text": final})
    except asyncio.CancelledError:
        db.finish_run(run_id, "cancelled", "")
        await events.emit(run_id, {"type": "cancelled", "message": "Stopped by user."})
        raise
    except Exception as e:  # noqa: BLE001
        err = e if isinstance(e, AgentError) else classify_error(e)
        db.finish_run(run_id, "error", str(err))
        await events.emit(run_id, {"type": "error", "message": suggest_action(err),
                                   "detail": str(err)})
    finally:
        await events.emit(run_id, {"type": "stream_end"})
