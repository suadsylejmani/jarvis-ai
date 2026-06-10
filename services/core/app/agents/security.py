"""Security agent (MVP 4). Three phases, demonstrating phase-based model routing:

  1. Scan      — deterministic Python scanners (no LLM): secrets, env safety,
                 route protection, dependency audit.
  2. Triage    — cheap model (Haiku) groups/dedupes raw output, drops noise.
  3. Review    — strong model (Opus) reads the actually-flagged code to confirm
                 real issues, assign severity, and propose fixes.

Read-only throughout — the agent cannot write, commit, or run arbitrary shell.
"""
import asyncio
from pathlib import Path
from anthropic import AsyncAnthropic

from .. import config, db, events
from ..routing.models import resolve
from ..tools import security as scanners
from ..tools.registry import SECURITY_TOOLS
from .errors import AgentError, classify_error, suggest_action
from .loop import run_tool_loop

TRIAGE_SYSTEM = """You are a security triage assistant. You receive raw output
from automated scanners. Group findings, drop obvious false positives and
duplicates, and return a concise bullet list of candidate issues worth a deeper
look. Be terse. Do not invent issues that aren't in the input."""

REVIEW_SYSTEM = """You are the Jarvis Security Reviewer — the final, authoritative pass.

You verify candidate findings against the real code (use read_file / git_diff /
the scanner tools) before reporting them. Discard anything you cannot confirm.

For each confirmed issue report: severity (CRITICAL/HIGH/MEDIUM/LOW), file:line,
why it is exploitable or risky, and a concrete, minimal fix. Cover: exposed
secrets, .env handling, unprotected/mutating API routes, broken authz, unsafe
client/server boundaries (secrets shipped to the browser), and dependency vulns.

You are READ-ONLY: you never edit, commit, or run shell commands. End with a
single-line verdict: `VERDICT: SAFE TO MERGE` | `VERDICT: NEEDS FIXES` |
`VERDICT: BLOCK`."""


async def run_security_review(run_id: str, user_message: str, workspace: Path) -> None:
    client = AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)
    try:
        # --- Phase 1: deterministic scanners ---------------------------------
        await events.emit(run_id, {"type": "assistant_text",
                                   "text": "🛡 Phase 1 — running deterministic scans…"})
        # Scanners shell out (npm audit, gitleaks) — keep them off the event loop.
        raw = await asyncio.to_thread(scanners.run_all, workspace)
        for name, out in raw.items():
            db.log_tool_call(run_id, name, {}, "ALLOW", "", out)
            await events.emit(run_id, {"type": "tool_result", "tool": name, "summary": out[:600]})
        raw_blob = "\n\n".join(f"## {k}\n{v}" for k, v in raw.items())

        # --- Phase 2: cheap triage (Haiku) -----------------------------------
        scan_model = resolve("security", "scan")
        triage_resp = await client.messages.create(
            model=scan_model, max_tokens=1500, system=TRIAGE_SYSTEM,
            messages=[{"role": "user", "content": raw_blob}],
        )
        db.log_usage(run_id, scan_model, triage_resp.usage.input_tokens,
                     triage_resp.usage.output_tokens)
        triage = "".join(b.text for b in triage_resp.content if b.type == "text")
        await events.emit(run_id, {"type": "assistant_text",
                                   "text": f"Phase 2 — triage ({scan_model}):\n{triage}"})

        # --- Phase 3: authoritative review (Opus, verifies by reading code) ---
        review_model = resolve("security", "final_review")
        await events.emit(run_id, {"type": "assistant_text",
                                   "text": f"🔎 Phase 3 — verifying with {review_model}…"})
        seed = (
            f"User request: {user_message or 'Full security review of the workspace.'}\n\n"
            f"Raw scanner output:\n{raw_blob}\n\n"
            f"Cheap-model triage:\n{triage}\n\n"
            "Produce the FINAL security report now. Read the flagged files to confirm "
            "each issue and discard false positives."
        )
        final = await run_tool_loop(run_id, review_model, REVIEW_SYSTEM, seed,
                                    SECURITY_TOOLS, workspace, max_turns=16)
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
