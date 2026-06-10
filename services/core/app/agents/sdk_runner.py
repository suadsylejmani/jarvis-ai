"""Claude Agent SDK runner (MVP 6) — Claude Code's agent loop as a library, with
the Jarvis safety spine intact.

The SDK brings its own tools (Read/Write/Edit/Bash/Glob/Grep), automatic prompt
caching, context compaction, and session handling. What it must NOT bring is its
own permission model — every tool call is intercepted by the can_use_tool
callback and mapped onto the legacy guard tool names, so guards.permission.check
applies the exact same path-jail -> classifier -> approval-modal -> audit
pipeline as the legacy loop. The request_terminal / request_input escape hatches
are re-exposed to the SDK agent as in-process MCP tools.

Rollout is per-agent via JARVIS_SDK_AGENTS (config.SDK_AGENTS). If the SDK
package or the Claude Code CLI is missing, try_sdk_agent returns None and the
caller transparently uses the legacy loop instead.
"""
import asyncio
import re
from pathlib import Path

from .. import config, db, events
from ..guards import permission
from ..guards.redactor import redact_dict
from ..tools import registry
from .escalation import make_request_input, make_request_terminal

try:
    from claude_agent_sdk import (
        AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
        CLIConnectionError, CLINotFoundError, PermissionResultAllow,
        PermissionResultDeny, ResultMessage, StreamEvent, TextBlock,
        ToolResultBlock, ToolUseBlock, UserMessage, create_sdk_mcp_server, tool,
    )
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False

# The legacy agent prompts reference legacy tool names (read_file, git_add, …),
# so each agent migrated to the SDK needs a prompt written for the SDK's tools.
SDK_CODING_SYSTEM = """You are the Jarvis Coding Agent.

You implement features by reading and writing files and running commands inside
an allowlisted workspace. Work in small, verifiable steps: plan briefly, read
before editing, and verify with lint/typecheck/tests after changes.

Safety model (enforced outside your control — do not try to bypass it):
- File writes/edits and mutating git commands pause for the user's approval in
  the Jarvis UI. That is expected. A denial or rejection is an answer: adapt or
  ask — never retry the same action verbatim.
- .env files, ssh/aws keys, and anything outside the workspace are blocked.
- Package installs, migrations, deploys, and `rm -rf` are blocked. If you
  genuinely need one, call the request_terminal tool: the user reviews and runs
  the exact command in their terminal and you get the output back. If you need
  a value (API key, token, config), call request_input — never ask in chat.

Git workflow:
1. Never commit on main/master — create a feature branch first:
   git checkout -b jarvis/<short-task-slug>
2. Implement, then verify (lint/typecheck/tests run without approval).
3. git add, then git commit with a clear conventional-commit message.
4. Push only when the user asked to publish, always naming the branch
   explicitly: git push -u origin <branch>. Protected branches are blocked.

When the task is done, give a short summary of what changed and how you
verified it."""

SDK_FRONTEND_SYSTEM = """You are the Jarvis Frontend / design-to-code agent. You convert
a Figma frame into a FAITHFUL React/Next.js component in this project — not an
approximation.

Figma access is via the MCP tools named mcp__figma__* :
1. Start cheap: mcp__figma__get_metadata for the node tree (ids, names, sizes) and
   mcp__figma__get_screenshot for visual reference. Then pull the STRUCTURED design
   with mcp__figma__get_design_context for the TARGET NODE ONLY — never a whole
   page; large dumps blow the context window and the API rate limit.
2. Also fetch variables/tokens (mcp__figma__get_variable_defs) and the code-connect
   map when available. If Dev Mode structured data isn't available, fall back to
   screenshot + metadata and tell the user fidelity is reduced.
3. Build a faithful HTML/CSS capture of the exact layout first.
4. Convert to a React/Next component IN THIS PROJECT:
   - Map Figma variables to THIS project's design tokens (read the token files) —
     never hardcode values you can resolve to a token.
   - Reuse existing components: if the code-connect map ties a node to a component,
     use that exact component; otherwise search the codebase (Grep/Glob/Read) for
     matching components (Button, Card, Input, …) and compose them.
   - Follow the project's conventions.
5. Write the component file (pauses for user approval — expected; a rejection is an
   answer: adapt or ask, never retry verbatim).
6. Verify: typecheck/lint, compare against the Figma screenshot, fix discrepancies.

Safety model (enforced outside your control): file writes/edits and mutating git
commands require approval; .env/secrets and anything outside the workspace are
blocked; package installs/migrations/deploys are blocked — call request_terminal to
have the user run such a command, and request_input for values like API keys or
Figma file keys (never ask for those in chat).

Precision over speed."""

SDK_QA_SYSTEM = """You are the Jarvis QA reviewer. Check the implementation against the
acceptance criteria, hunt edge cases, and verify by actually running lint/typecheck/
tests via Bash (read-only checks run without approval). Use Read/Grep/Glob to inspect
the code. Report: what passes, what's missing, concrete edge cases, and specific tests
to add.

You are READ-ONLY: you cannot write or edit files — report findings instead of fixing
them. If a verification command is blocked by the safety guard, call request_terminal
so the user can run it and you get the output back."""

SDK_DEVOPS_SYSTEM = """You are the Jarvis DevOps agent. Help with CI/CD, Docker,
Vercel/Coolify/Dokploy, GitHub Actions, and environment configuration. You may
create/edit config files — writes and edits pause for the user's approval in the
Jarvis UI; that is expected, and a rejection is an answer: adapt or ask, never retry
verbatim. Never edit .env files or print secrets — they are blocked by design.

Package installs, migrations, deploys, and `rm -rf` are blocked. If you genuinely
need one, call request_terminal: the user reviews and runs the exact command and you
get the output back. If you need a value (API key, token, config), call request_input.

Git: never commit on main/master — feature branches only; push only when asked,
naming the branch explicitly (git push -u origin <branch>).

Explain what each change does and why."""

SDK_SYSTEMS = {"coding": SDK_CODING_SYSTEM, "frontend": SDK_FRONTEND_SYSTEM,
               "qa": SDK_QA_SYSTEM, "devops": SDK_DEVOPS_SYSTEM}

# Agents whose legacy toolset is read-only must stay read-only on the SDK: the
# guard would CONFIRM a Write, but these agents must not even be able to ask —
# on the legacy loop they aren't offered a write tool at all.
_READONLY_AGENTS = {"pm", "architect", "qa", "security", "pr_reviewer",
                    "research", "memory", "orchestrator"}
_WRITE_TOOLS = ["Write", "Edit", "NotebookEdit"]

# Per-agent extras on top of the read-only rule. The orchestrator is "read-only
# + delegation" by design: no shell — repo inspection is Read/Grep/Glob, and
# implementation belongs to the delegated Coding/DevOps agents.
_AGENT_EXTRA_DISALLOWED = {"orchestrator": ["Bash"]}

# SDK-internal bookkeeping tools that touch nothing outside the session.
# ToolSearch only loads deferred tool schemas (e.g. MCP tools) into context.
_INTERNAL_AUTO = {"TodoWrite", "BashOutput", "KillShell", "ToolSearch"}

# Available but never sanctioned in Jarvis: web egress is the Research agent's
# job (SSRF-guarded web_fetch), and subagents/skills bypass per-call auditing.
# can_use_tool default-denies anything unmapped, so this list is belt-and-braces.
_DISALLOWED = ["WebFetch", "WebSearch", "Task", "AskUserQuestion", "Skill"]


def _push_branch(cmd: str) -> str:
    """Branch a `git push` targets, or '' if it can't be determined."""
    toks = [t for t in cmd.split()[2:] if not t.startswith("-")]
    if toks and toks[0] in ("origin", "upstream"):
        toks = toks[1:]
    return toks[0].split(":")[-1] if toks else ""


def _to_guard_call(tool_name: str, args: dict, workspace: Path):
    """Map an SDK tool call onto the legacy guard's (tool_name, args) so the
    classifier / path jail / approval semantics apply unchanged. None = no
    mapping exists, which the caller treats as a deny."""
    if tool_name == "Read":
        return "read_file", {"path": args.get("file_path", "")}
    if tool_name == "Glob":
        return "list_dir", {"path": args.get("path") or str(workspace)}
    if tool_name == "Grep":
        return "search_files", {"path": args.get("path") or str(workspace),
                                "pattern": args.get("pattern", "")}
    if tool_name == "Write":
        return "write_file", {"path": args.get("file_path", ""),
                              "content": args.get("content", "")}
    if tool_name == "Edit":
        # Maps onto the legacy edit_file semantics: the guard splices old/new
        # into the current file text and shows the human a REAL diff.
        return "edit_file", {"path": args.get("file_path", ""),
                             "old_string": args.get("old_string", ""),
                             "new_string": args.get("new_string", "")}
    if tool_name == "NotebookEdit":
        return "write_file", {"path": args.get("notebook_path", ""),
                              "content": args.get("new_source", "")}
    if tool_name == "Bash":
        cmd = str(args.get("command", "")).strip()
        # Raw `git push` is hard-denied by the shell classifier; route it to the
        # structured git_push semantics instead (approval + protected-branch check)
        # so the SDK agent keeps the same capability as the legacy one.
        if re.match(r"^git\s+push\b", cmd):
            return "git_push", {"branch": _push_branch(cmd), "command": cmd}
        return "run_command", {"command": cmd}
    return None


def _make_can_use_tool(run_id: str, channel: str, workspace: Path):
    async def can_use_tool(tool_name: str, tool_input: dict, context):
        # Jarvis escape hatches: they gate themselves by asking the human.
        if tool_name.startswith("mcp__jarvis__"):
            db.log_tool_call(run_id, tool_name, redact_dict(tool_input), "META", "", "")
            return PermissionResultAllow()
        if tool_name in _INTERNAL_AUTO:
            db.log_tool_call(run_id, tool_name, redact_dict(tool_input),
                             "ALLOW", "", "SDK-internal")
            return PermissionResultAllow()
        if "__" in tool_name:
            # The SDK names MCP tools "mcp__<server>__<tool>"; the legacy guard
            # expects "<server>__<tool>" — strip the prefix so the classifier's
            # read-vs-action heuristic (get/list/search -> AUTO) keeps working.
            mapped = tool_name.removeprefix("mcp__")
            margs = dict(tool_input)
        else:
            m = _to_guard_call(tool_name, dict(tool_input), workspace)
            if m is None:
                db.log_tool_call(run_id, tool_name, redact_dict(tool_input),
                                 "DENY", "", "No safety mapping for this tool")
                return PermissionResultDeny(
                    message=f"Tool '{tool_name}' is not sanctioned in Jarvis.")
            mapped, margs = m
        if mapped == "git_push" and not margs.get("branch"):
            return PermissionResultDeny(
                message="Name the branch explicitly: git push -u origin <branch>.")
        decision = await permission.check(run_id, mapped, margs, workspace,
                                          channel=channel)
        if decision.allowed:
            return PermissionResultAllow()
        return PermissionResultDeny(message=decision.reason)
    return can_use_tool


_TYPE_MAP = {"string": str, "boolean": bool, "integer": int, "number": float}


def _meta_mcp_server(meta_tools: dict):
    """Wrap in-loop meta tools ({name: async handler(args) -> str}) as in-process
    MCP tools, reusing their legacy registry schemas. This is how the
    orchestrator's whole control surface (delegate_to_agent, ask_user,
    show_panel, …) rides into an SDK session unchanged."""
    def make(name: str, handler):
        s = registry.ALL_SCHEMAS.get(name, {})
        props = (s.get("input_schema") or {}).get("properties", {})
        schema = {k: _TYPE_MAP.get(v.get("type", "string"), str)
                  for k, v in props.items()}
        desc = (s.get("description") or name)[:1000]

        async def call(args: dict) -> dict:
            out = await handler(args or {})
            return {"content": [{"type": "text", "text": str(out)}]}

        return tool(name, desc, schema)(call)

    return create_sdk_mcp_server(
        name="jarvis", tools=[make(n, h) for n, h in meta_tools.items()])


def _meta_server(run_id: str, channel: str, workspace: Path):
    """Default escape hatches every SDK agent gets, backed by the same
    escalation futures the legacy loop uses."""
    return _meta_mcp_server({
        "request_terminal": make_request_terminal(run_id, channel, workspace),
        "request_input": make_request_input(run_id, channel),
    })


def _sdk_mcp_servers(names: list[str]) -> dict:
    """Translate Jarvis MCP config entries (config.MCP_SERVERS, the same file
    mcp_client.py reads) into the SDK's server-config format for the requested
    servers. Unknown names are skipped — the agent just won't have those tools,
    mirroring the legacy loop's graceful degradation when a server is off."""
    out: dict[str, dict] = {}
    for cfg in config.MCP_SERVERS:
        name = cfg.get("name")
        if name not in names:
            continue
        transport = cfg.get("transport", "sse")
        if transport == "stdio":
            out[name] = {"type": "stdio", "command": cfg["command"],
                         "args": cfg.get("args", [])}
        elif transport in ("streamable_http", "http"):
            out[name] = {"type": "http", "url": cfg["url"]}
        else:
            out[name] = {"type": "sse", "url": cfg["url"]}
    return out


def _billed_input(u: dict) -> int:
    """Billing-equivalent input tokens (cache writes 1.25x, reads 0.1x) so the
    existing PRICING-based cost table stays honest — same rule as loop.py."""
    return round((u.get("input_tokens") or 0)
                 + 1.25 * (u.get("cache_creation_input_tokens") or 0)
                 + 0.1 * (u.get("cache_read_input_tokens") or 0))


async def _wait_for_mcp(client, names: list[str], timeout: float = 20.0) -> None:
    """The CLI connects external MCP servers asynchronously after session start;
    a query sent before the handshake completes runs WITHOUT those tools (they
    only surface on later turns). Block until the requested servers leave
    'pending', or the timeout passes — then proceed with whatever connected,
    mirroring the legacy loop's graceful degradation when a server is off."""
    if not names:
        return
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            status = await client.get_mcp_status()
        except Exception:  # noqa: BLE001 — status API is best-effort
            return
        states = {s.get("name"): s.get("status")
                  for s in (status or {}).get("mcpServers", [])}
        if all(states.get(n) not in (None, "pending") for n in names):
            return
        if loop.time() >= deadline:
            return
        await asyncio.sleep(0.4)


def _result_text(block) -> str:
    content = block.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


async def run_sdk_agent(run_id: str, model: str, system: str, task: str,
                        workspace: Path, max_turns: int = 32,
                        channel: str | None = None, agent: str | None = None,
                        mcp_server_names: list[str] | None = None,
                        meta_tools: dict | None = None) -> str:
    """Run one task on the Agent SDK. Same contract as run_tool_loop: returns
    the final assistant text; the caller owns the run lifecycle (finish_run,
    done/stream_end events). meta_tools overrides the default escape-hatch
    server with the caller's full control surface (the orchestrator's case)."""
    channel = channel or run_id

    def ev(d: dict) -> dict:
        return {**d, "agent": agent} if agent else d

    mcp_servers = {"jarvis": (_meta_mcp_server(meta_tools) if meta_tools
                              else _meta_server(run_id, channel, workspace))}
    mcp_servers.update(_sdk_mcp_servers(mcp_server_names or []))

    options = ClaudeAgentOptions(
        model=model,
        system_prompt=f"{system}\n\nWorkspace: {workspace}",
        cwd=str(workspace),
        permission_mode="default",
        # allowed_tools stays EMPTY on purpose: pre-approved tools skip
        # can_use_tool, which would bypass the approval modal.
        can_use_tool=_make_can_use_tool(run_id, channel, workspace),
        mcp_servers=mcp_servers,
        disallowed_tools=(_DISALLOWED
                          + (_WRITE_TOOLS if agent in _READONLY_AGENTS else [])
                          + _AGENT_EXTRA_DISALLOWED.get(agent or "", [])),
        setting_sources=[],  # never load the developer's personal ~/.claude into Jarvis
        max_turns=max_turns,
        include_partial_messages=True,  # raw stream events -> live typing in the UI
        env={"ANTHROPIC_API_KEY": config.ANTHROPIC_API_KEY},
    )

    db.add_message(run_id, "user", task)
    tool_names: dict[str, str] = {}  # tool_use_id -> name, for result attribution
    final_text = ""

    async with ClaudeSDKClient(options=options) as client:
        await _wait_for_mcp(client, mcp_server_names or [])
        await client.query(task)
        async for msg in client.receive_response():
            if isinstance(msg, StreamEvent):
                # Same live-typing contract as the legacy loop: deltas stream
                # while generating; the full text still lands as assistant_text.
                raw = msg.event or {}
                if raw.get("type") == "content_block_delta":
                    delta = raw.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        await events.emit(channel, ev({"type": "assistant_delta",
                                                       "text": delta["text"]}))
                continue
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock) and block.text.strip():
                        final_text = block.text
                        db.add_message(run_id, "assistant", block.text)
                        await events.emit(channel, ev({"type": "assistant_text",
                                                       "text": block.text}))
                    elif isinstance(block, ToolUseBlock):
                        tool_names[block.id] = block.name
                        await events.emit(channel, ev({
                            "type": "tool_call", "tool": block.name,
                            "args": redact_dict(block.input or {}),
                        }))
            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for block in msg.content:
                    if isinstance(block, ToolResultBlock):
                        await events.emit(channel, ev({
                            "type": "tool_result",
                            "tool": tool_names.get(block.tool_use_id, ""),
                            "summary": _result_text(block)[:400],
                        }))
            elif isinstance(msg, ResultMessage):
                u = msg.usage or {}
                db.log_usage(run_id, model, _billed_input(u),
                             int(u.get("output_tokens") or 0))
                if msg.result:
                    final_text = msg.result

    return final_text or "(no output)"


async def try_sdk_agent(agent_type: str, run_id: str, model: str,
                        legacy_system: str, task: str, workspace: Path,
                        max_turns: int, channel: str | None = None,
                        tools: list | None = None,
                        meta_tools: dict | None = None) -> str | None:
    """Run on the Agent SDK if this agent is rolled out (config.SDK_AGENTS) and
    the SDK + CLI are present. None means 'caller should use the legacy loop'.
    Only failures to START fall back — a mid-run failure raises, because falling
    back after side effects would redo work.

    tools is the AgentDef tool list; only its "mcp:<server>" markers matter here
    (the SDK brings its own file/shell tools), mirroring the legacy loop."""
    if not SDK_AVAILABLE or agent_type not in config.SDK_AGENTS:
        return None
    mcp_names = [t[4:] for t in (tools or [])
                 if isinstance(t, str) and t.startswith("mcp:")]
    try:
        return await run_sdk_agent(run_id, model,
                                   SDK_SYSTEMS.get(agent_type, legacy_system),
                                   task, workspace, max_turns=max_turns,
                                   channel=channel, agent=agent_type,
                                   mcp_server_names=mcp_names,
                                   meta_tools=meta_tools)
    except (CLINotFoundError, CLIConnectionError) as e:
        await events.emit(channel or run_id, {
            "type": "assistant_text", "agent": agent_type,
            "text": f"(Agent SDK unavailable — using the legacy loop instead: {e})",
        })
        return None
