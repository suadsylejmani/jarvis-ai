"""request_terminal — human-in-the-loop escape hatch.

When an agent needs something it can't do under the safety guard (git init, package
install, reading outside the workspace, etc.), it calls request_terminal. A terminal
window pops on the UI pre-filled with the command; the human reviews/edits and runs it;
the command's OUTPUT is fed back to the agent so it knows what happened and continues.

It blocks (awaits a future) until the human runs it — resolved by POST /api/terminal/run.
"""
import asyncio
import uuid
from pathlib import Path

from .. import db, events

TERMINAL_TIMEOUT = 900  # 15 min for a human to act


async def request_value(run_id: str, channel: str, label: str,
                        secret: bool = False, timeout: int = 600) -> str | None:
    """Ask the user for one typed value and return it RAW (None if they declined
    or didn't answer). make_request_input is the model-facing wrapper around the
    same flow; this variant is for code that needs the value itself — e.g.
    error-driven escalation asking for a fresh API key after a 401."""
    iid = uuid.uuid4().hex
    fut = events.register_approval(iid)
    db.create_approval(run_id, "input", {"label": label, "secret": secret}, "medium")
    await events.emit(channel, {"type": "input_request", "id": iid,
                                "label": label, "secret": secret})
    try:
        value = await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        events.discard_approval(iid)
        return None
    if value == "__DECLINED__":
        return None
    return value or None


def make_request_input(run_id: str, channel: str):
    """Ask the user for a typed value (API key, token, file key, …) via an input
    window. Secrets are masked and never logged. The user can decline."""
    async def request_input(args: dict) -> str:
        label = (args.get("label") or "Jarvis needs a value").strip()
        secret = bool(args.get("secret"))
        iid = uuid.uuid4().hex
        fut = events.register_approval(iid)
        db.create_approval(run_id, "input", {"label": label, "secret": secret}, "medium")
        await events.emit(channel, {"type": "input_request", "id": iid,
                                    "label": label, "secret": secret})
        try:
            value = await asyncio.wait_for(fut, timeout=600)
        except asyncio.TimeoutError:
            events.discard_approval(iid)
            return "The user did not provide the value in time."
        if value == "__DECLINED__":
            return "The user declined to provide this value."
        return f"The user provided the requested value: {value}"
    return request_input


def make_request_terminal(run_id: str, channel: str, workspace: Path):
    async def request_terminal(args: dict) -> str:
        command = (args.get("command") or "").strip()
        reason = (args.get("reason") or "").strip()
        if not command:
            return "No command provided to run."
        tid = uuid.uuid4().hex
        fut = events.register_approval(tid)
        db.create_approval(run_id, "terminal", {"command": command, "reason": reason}, "high")
        await events.emit(channel, {
            "type": "terminal_request", "id": tid,
            "command": command, "reason": reason, "workspace": str(workspace),
        })
        try:
            output = await asyncio.wait_for(fut, timeout=TERMINAL_TIMEOUT)
        except asyncio.TimeoutError:
            events.discard_approval(tid)
            return "The user did not run the command in time."
        return (f"The user ran a command in the terminal. Output:\n{output}\n"
                "Use this result to continue your work.")
    return request_terminal
