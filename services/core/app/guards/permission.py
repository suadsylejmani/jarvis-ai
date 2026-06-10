"""Permission guard — the single chokepoint every tool call passes through.

Order of guards:
  1. Path jail        (filesystem ops must resolve inside the allowlist)
  2. Classifier       (AUTO | CONFIRM | DENY)
  3. Redactor         (sanitise args before logging / approval display)
  4. Approval gate    (CONFIRM -> create approval, emit event, await human)
  5. Audit log        (every decision recorded, redacted, before execution)

Returns a Decision the caller uses to either run the tool or feed a denial
message back to the model.
"""
import asyncio
import difflib
from dataclasses import dataclass
from pathlib import Path

from .. import db, events
from ..config import APPROVAL_TIMEOUT_SECONDS, READ_ROOTS, WRITE_ROOTS
from . import classifier
from .path_jail import resolve_in_roots, PathJailError
from .redactor import redact, redact_dict

# Reads may range over READ_ROOTS (home); everything else is sandbox-only.
_READ_TOOLS = {"read_file", "list_dir", "search_files"}

_DIFF_LIMIT = 6000


def _write_diff(resolved_path: str, args: dict) -> str:
    """Unified diff of what a write_file approval would change — what the human
    reviews in the modal instead of a JSON blob of the new content. Empty string
    means no diff could be computed (binary/unreadable) — the UI falls back to
    showing the raw args."""
    if not resolved_path:
        return ""
    p = Path(resolved_path)
    try:
        old = p.read_text(errors="replace") if p.exists() else ""
    except Exception:  # noqa: BLE001
        return ""
    if "old_string" in args:  # SDK Edit: splice the replacement into the file
        old_s = str(args.get("old_string", ""))
        if old_s and old_s not in old:
            return ""  # stale edit — the SDK will reject it; don't show a fake diff
        new = old.replace(old_s, str(args.get("new_string", "")), 1)
    else:
        new = str(args.get("content", ""))
    diff = "\n".join(difflib.unified_diff(
        old.splitlines(), new.splitlines(),
        fromfile=f"a/{p.name}", tofile=f"b/{p.name}", lineterm=""))
    return redact(diff[:_DIFF_LIMIT])


@dataclass
class Decision:
    allowed: bool
    reason: str
    resolved_path: str = ""


async def check(run_id: str, tool_name: str, args: dict, workspace: Path,
                channel: str | None = None) -> Decision:
    # DB rows attribute to run_id (the acting agent's run); UI events go to
    # channel — the SSE queue the user is actually subscribed to. For delegated
    # sub-agents these differ: without the channel, approval modals would land
    # on the child run's queue that no one is draining.
    channel = channel or run_id
    redacted = redact_dict(args)
    resolved_path = ""

    # 1. Path jail (only for tools that take a path) ---------------------------
    # Reads are allowed across READ_ROOTS (home); writes/others stay in the sandbox.
    if "path" in args:
        roots = READ_ROOTS if tool_name in _READ_TOOLS else WRITE_ROOTS
        try:
            resolved_path = str(resolve_in_roots(str(args["path"]), workspace, roots))
        except PathJailError as e:
            db.log_tool_call(run_id, tool_name, redacted, "DENY", str(args.get("path")), str(e))
            await events.emit(channel, {"type": "tool_denied", "tool": tool_name, "reason": str(e)})
            return Decision(False, str(e))

    # 2. Classify --------------------------------------------------------------
    decision, reason = classifier.classify(tool_name, args)

    # 3 + 5. Hard deny ---------------------------------------------------------
    if decision == classifier.DENY:
        db.log_tool_call(run_id, tool_name, redacted, "DENY", resolved_path, reason)
        await events.emit(channel, {"type": "tool_denied", "tool": tool_name, "reason": reason})
        return Decision(False, reason, resolved_path)

    # 4. Approval gate ---------------------------------------------------------
    if decision == classifier.CONFIRM:
        approval_id = db.create_approval(run_id, tool_name, redacted, "medium")
        fut = events.register_approval(approval_id)
        request = {
            "type": "approval_request",
            "approval_id": approval_id,
            "tool": tool_name,
            "reason": reason,
            "args": redacted,
        }
        if tool_name in ("write_file", "edit_file"):
            diff = await asyncio.to_thread(_write_diff, resolved_path, args)
            if diff:
                request["diff"] = diff
        await events.emit(channel, request)
        try:
            result = await asyncio.wait_for(fut, timeout=APPROVAL_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            result = "rejected"
            events.resolve_approval(approval_id, "rejected")
        db.decide_approval(approval_id, result)

        if result != "approved":
            db.log_tool_call(run_id, tool_name, redacted, "REJECTED", resolved_path, "User rejected")
            await events.emit(channel, {"type": "tool_rejected", "tool": tool_name})
            return Decision(False, "User rejected this action.", resolved_path)

    # AUTO or approved CONFIRM -> allowed.
    db.log_tool_call(run_id, tool_name, redacted, "ALLOW", resolved_path, "")
    return Decision(True, reason, resolved_path)
