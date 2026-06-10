"""Jarvis Orchestrator (MVP 5). The main controller: understands the request,
plans, delegates to specialist sub-agents, asks the user when blocked, and
summarizes. Sub-agents run as child runs but stream to the orchestrator's channel
so the user sees the whole team working live.

The Orchestrator itself is read-only + delegation. All file mutation happens inside
delegated agents (Coding/DevOps), where the permission guard enforces approvals.
"""
import uuid
from pathlib import Path

from .. import config, db, events
from ..config import APPROVAL_TIMEOUT_SECONDS
from ..routing.models import resolve
from ..tools.registry import READONLY_TOOLS
from ..conversations import build_context, update_summary, ensure_title
from ..youtube import resolve_video_id
from .definitions import AGENTS, VALID_AGENTS
from .errors import AgentError, classify_error, suggest_action
from .escalation import make_request_terminal, make_request_input, request_value
from .loop import run_tool_loop
from .sdk_runner import try_sdk_agent

import asyncio

ORCH_SYSTEM = """You are Jarvis, the orchestrator of a team of specialist agents.

Your job: understand the user's request, make a brief plan, and DELEGATE the work —
you coordinate, you do not implement directly. You have read-only access to inspect
the repo (read_file, list_dir, git_diff) plus two control tools.

Available specialists (delegate_to_agent):
- pm          break work into prioritized tasks + acceptance criteria
- architect   technical design (data model, APIs, structure)
- frontend    convert a Figma frame into faithful React/Next code (design-to-code, uses Figma)
- coding      implement features on a feature branch (can write/commit/push)
- qa          review against criteria, find edge cases, run tests
- security    scan & review for vulnerabilities (read-only)
- pr_reviewer review the final diff, draft PR title/body
- research    look up docs / best practices (web_fetch)
- devops      CI/CD, Docker, deploy config
- memory      recall and store durable project context

Rules:
- BE CONCISE — your replies are spoken aloud. Keep them short and to the point.
  NEVER read long strings out loud or echo them character-by-character: URLs, file
  keys, node ids, tokens, hashes, paths. Acknowledge them briefly ("Got the Figma
  link" / "Using node 1867:47330") and move on. Don't repeat back what the user said.
- Each delegate_to_agent task must be SELF-CONTAINED — the sub-agent cannot see this
  conversation. Include the file paths, branch name, and acceptance criteria it needs.
- A typical feature flow: memory(recall) -> pm -> architect -> ask_user to approve the
  plan -> coding -> qa -> security -> coding(fix) -> pr_reviewer -> summarize and
  ask_user before pushing/PR.
- Use ask_user only for genuinely blocking decisions or before risky actions
  (push/PR/deploy). Don't over-ask.
- Risky file actions inside Coding/DevOps already prompt the user for approval
  automatically — you don't need to re-ask for individual writes/commits.
- Finish with a clear, structured summary: what each agent did, the result, the cost,
  and any decision you need from the user.

Interruptions / asides / authority over agents:
- The user may interject mid-task with an aside ("by the way, also add X").
  Acknowledge it briefly, handle it (answer it, or fold it into the current plan as
  a new task), then EXPLICITLY resume and continue the previous task/explanation
  where you left off — you have the prior turn in context, so never drop the thread.
- You have FULL AUTHORITY over every specialist. If the user tells you to change,
  correct, stop, or redirect an agent's work (e.g. "tell the Architect to use
  Postgres instead"), do it: re-delegate to that agent with the correction via
  delegate_to_agent. You are always available to the user even while agents work.
- If an aside changes the plan, state the updated plan, then carry on.

Showing activity:
- If the user asks to see / show / "pop up" / open what you or a specific agent is
  doing (the plan, the coding agent, the files being changed, etc.), call show_panel
  with target = 'plan', 'all', or a specific agent name (coding, qa, security, pm,
  architect, research, devops, memory, pr_reviewer). This opens a live window for them.
- If the user asks to see their chat history / sessions / "what chats do we have",
  call show_panel with target 'history' — a window listing every session's title.

Concurrent work / status:
- You can accept a NEW task even while other agents are still working — just handle it
  (delegate as usual). Both proceed in parallel; you may have several tasks in flight.
- If the user asks what's being worked on / "what are you doing" / "what are the agents
  doing", call agent_status to see every currently-active agent and its task, then tell
  the user — including when two separate tasks are running at once.

When you (or an agent) are blocked:
- If an action is denied by the safety guard but the user could do it (git init,
  installing a package, running a migration, reading a file outside the workspace),
  do NOT give up — call request_terminal with the exact command and a short reason.
  The user runs it in a terminal window and you get the output back; then continue.
- If you need a VALUE from the user (an API key, access token, Figma file key, config
  value), call request_input with a clear label and secret=true for keys/tokens. A small
  input window appears; do NOT ask for keys by voice (don't make the user read out a key).

Browser / media:
- If the user asks to play a song/music/video on YouTube, call play_youtube with a
  query (e.g. "lofi hip hop radio"). To open any website, call open_url with a full
  https URL. Confirm what you're playing/opening.

Conversation management:
- You are given the active conversation's summary and recent turns — use them; never
  ask the user to repeat context you already have.
- If the user wants to start fresh ("new chat", "let's start something new"), call
  new_conversation with a short title; the current thread is archived automatically.
- If the user wants to return to past work ("let's go back to the auth project"),
  call resume_conversation with their description; you'll get that thread's summary
  back so you can continue seamlessly.
- CONTEXT BUDGET: the context block tells you how many tokens this session has used out
  of the 100,000 budget. When it is at/over the budget, proactively ask_user whether to
  keep going in a fresh session; if they agree, call fork_conversation (it carries the
  summary forward into a clean window so you continue the SAME task without the bloat).
"""

SUBAGENT_MAX_TURNS = 32

# Appended to ORCH_SYSTEM when the orchestrator itself runs on the Agent SDK
# (JARVIS_SDK_AGENTS includes "orchestrator" — off by default).
_SDK_ORCH_NOTE = """

(Agent SDK runtime notes: your control tools — delegate_to_agent, ask_user,
show_panel, request_terminal, request_input, and the rest — appear with an
mcp__jarvis__ prefix; they are the same tools. For repo inspection use
Read/Grep/Glob. You have no shell and cannot write files — by design:
delegate implementation to the specialists.)"""


def _make_ask_user(channel: str):
    async def ask_user(args: dict) -> str:
        question = str(args.get("question", "")).strip()
        qid = uuid.uuid4().hex
        fut = events.register_approval(qid)
        await events.emit(channel, {"type": "question", "question_id": qid, "text": question})
        try:
            answer = await asyncio.wait_for(fut, timeout=APPROVAL_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            events.discard_approval(qid)
            return "(no answer — user did not respond in time)"
        await events.emit(channel, {"type": "question_answered", "question_id": qid})
        return answer or "(empty answer)"
    return ask_user


def _make_delegate(parent_run_id: str, channel: str, workspace: Path,
                   conversation_id: str | None = None):
    async def delegate_to_agent(args: dict) -> str:
        agent_type = str(args.get("agent", "")).strip()
        task = str(args.get("task", "")).strip()
        if agent_type not in VALID_AGENTS:
            return f"ERROR: unknown agent '{agent_type}'. Valid: {sorted(VALID_AGENTS)}"

        cfg = AGENTS[agent_type]
        child = db.create_run(agent_type, cfg.model, task, parent_run_id=parent_run_id,
                              conversation_id=conversation_id)
        await events.emit(channel, {"type": "agent_start", "agent": agent_type,
                                    "agent_name": cfg.name, "task": task[:300]})
        # Every delegated agent can escalate a blocked command to the human terminal.
        sub_tools = cfg.tools + ["request_terminal"]
        sub_tools = sub_tools + ["request_input"]
        sub_meta = {
            "request_terminal": make_request_terminal(child, channel, workspace),
            "request_input": make_request_input(child, channel),
        }
        try:
            # Migrated agents (config.SDK_AGENTS) run on the Claude Agent SDK;
            # None means not rolled out / SDK unavailable -> legacy loop.
            output = await try_sdk_agent(agent_type, child, cfg.model, cfg.system,
                                         task, workspace, SUBAGENT_MAX_TURNS, channel,
                                         tools=cfg.tools)
            if output is None:
                output = await run_tool_loop(
                    child, cfg.model, cfg.system, task, sub_tools, workspace,
                    max_turns=SUBAGENT_MAX_TURNS, channel=channel, agent=agent_type,
                    meta_tools=sub_meta,
                )
            db.finish_run(child, "completed", output)
        except asyncio.CancelledError:
            db.finish_run(child, "cancelled", "")
            raise  # the orchestrator's own handler closes out the parent run
        except Exception as e:  # noqa: BLE001
            err = e if isinstance(e, AgentError) else classify_error(e)
            db.finish_run(child, "error", str(err))
            hint = (" The failure looks transient — re-delegating may succeed."
                    if err.retryable else "")
            output = (f"ERROR from {agent_type}: {err}. "
                      f"Suggested action: {suggest_action(err)}{hint}")
        await events.emit(channel, {"type": "agent_end", "agent": agent_type,
                                    "agent_name": cfg.name})
        return output

    return delegate_to_agent


def _make_new_conversation(current_cid: str | None, channel: str):
    async def new_conversation(args: dict) -> str:
        title = (args.get("title") or "New conversation").strip()
        if current_cid:
            db.update_conversation(current_cid, status="archived")
        ncid = db.create_conversation(title)
        await events.emit(channel, {"type": "conversation_switch",
                                    "conversation_id": ncid, "title": title})
        return f"Started a new conversation '{title}'. Previous thread archived. " \
               f"Future turns continue in this new thread."
    return new_conversation


def _make_agent_status(self_run_id: str):
    async def agent_status(args: dict) -> str:
        rows = db.active_runs(exclude_id=self_run_id)
        if not rows:
            return "No other agents are currently working."
        lines = [f"- {r['agent']}: {r['task'][:90]} (currently: {r['latest']})" for r in rows]
        return "Currently active in parallel:\n" + "\n".join(lines)
    return agent_status


def _make_show_panel(channel: str):
    async def show_panel(args: dict) -> str:
        target = (args.get("target") or "plan").strip().lower()
        await events.emit(channel, {"type": "open_panel", "target": target})
        return f"Opened a live '{target}' panel for the user."
    return show_panel


def _make_play_youtube(channel: str):
    async def play_youtube(args: dict) -> str:
        query = (args.get("query") or "").strip()
        if not query:
            return "No song/query given."
        video_id = await resolve_video_id(query)
        await events.emit(channel, {"type": "play_youtube", "query": query, "video_id": video_id})
        return (f"Playing '{query}' on YouTube." if video_id
                else f"Couldn't resolve a video for '{query}'; opened YouTube search instead.")
    return play_youtube


def _make_stop_media(channel: str):
    async def stop_media(args: dict) -> str:
        await events.emit(channel, {"type": "stop_media"})
        return "Stopped the media."
    return stop_media


def _make_open_url(channel: str):
    async def open_url(args: dict) -> str:
        url = (args.get("url") or "").strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            return "Refused: only http(s) URLs."
        await events.emit(channel, {"type": "open_url", "url": url})
        return f"Opened {url} in the browser."
    return open_url


def _make_fork_conversation(current_cid: str | None, channel: str):
    async def fork_conversation(args: dict) -> str:
        conv = db.get_conversation(current_cid) if current_cid else None
        summary = (conv.get("summary") if conv else "") or ""
        title = (args.get("title") or (f"{conv['title']} (cont.)" if conv else "Continued session"))
        if current_cid:
            db.update_conversation(current_cid, status="archived")
        ncid = db.create_conversation(title)
        db.update_conversation(ncid, summary=summary)   # carry forward only the summary
        await events.emit(channel, {"type": "conversation_switch",
                                    "conversation_id": ncid, "title": title})
        return (f"Started a fresh session '{title}' with a clean context window, carrying "
                f"forward the summary of what we were doing. Continue from here.")
    return fork_conversation


def _make_resume_conversation(channel: str):
    async def resume_conversation(args: dict) -> str:
        q = (args.get("query") or "").strip()
        conv = db.find_conversation(q)
        if not conv:
            avail = ", ".join(c["title"] for c in db.list_conversations(10)) or "none yet"
            return f"No saved conversation matches '{q}'. Available: {avail}"
        db.update_conversation(conv["id"], status="active")
        await events.emit(channel, {"type": "conversation_switch",
                                    "conversation_id": conv["id"], "title": conv["title"]})
        return f"Resuming '{conv['title']}'. Here is where we left off:\n" \
               f"{conv.get('summary') or '(no summary recorded yet)'}"
    return resume_conversation


async def run_orchestrator(run_id: str, user_message: str, workspace: Path,
                           conversation_id: str | None = None) -> None:
    model = resolve("orchestrator")
    meta_tools = {
        "delegate_to_agent": _make_delegate(run_id, run_id, workspace, conversation_id),
        "ask_user": _make_ask_user(run_id),
        "new_conversation": _make_new_conversation(conversation_id, run_id),
        "resume_conversation": _make_resume_conversation(run_id),
        "fork_conversation": _make_fork_conversation(conversation_id, run_id),
        "show_panel": _make_show_panel(run_id),
        "play_youtube": _make_play_youtube(run_id),
        "stop_media": _make_stop_media(run_id),
        "open_url": _make_open_url(run_id),
        "agent_status": _make_agent_status(run_id),
        "request_terminal": make_request_terminal(run_id, run_id, workspace),
        "request_input": make_request_input(run_id, run_id),
    }
    tools = READONLY_TOOLS + ["delegate_to_agent", "ask_user", "new_conversation",
                              "resume_conversation", "fork_conversation", "show_panel",
                              "play_youtube", "stop_media", "open_url", "agent_status",
                              "request_terminal", "request_input"]
    # Conversation context changes every turn; the system prompt must stay
    # byte-identical across turns or the cached tools+system prefix is
    # invalidated (prompt caching is a prefix match) — so it rides in the
    # user turn instead.
    system = ORCH_SYSTEM + f"\n\nWorkspace: {workspace}"
    context = build_context(conversation_id)
    seed = (f"<conversation_context>\n{context}\n</conversation_context>\n\n{user_message}"
            if context else user_message)
    try:
        final = ""
        for attempt in (0, 1):
            try:
                # When rolled out (JARVIS_SDK_AGENTS includes "orchestrator"),
                # the orchestrator runs on the Agent SDK with its whole control
                # surface exposed as in-process MCP tools. None -> legacy loop.
                final = await try_sdk_agent(
                    "orchestrator", run_id, model, ORCH_SYSTEM + _SDK_ORCH_NOTE,
                    seed, workspace, 45, channel=run_id, meta_tools=meta_tools)
                if final is None:
                    final = await run_tool_loop(
                        run_id, model, system, seed, tools, workspace, max_turns=45,
                        channel=run_id, agent="orchestrator", meta_tools=meta_tools,
                    )
                break
            except Exception as e:  # noqa: BLE001
                err = e if isinstance(e, AgentError) else classify_error(e)
                # Error-driven escalation: a rejected API key is fixable by the
                # human right now — ask once, apply, and retry the run.
                if attempt == 0 and err.needs_human and getattr(err, "kind", "") == "api_key":
                    value = await request_value(run_id, run_id,
                                                err.input_label or "Anthropic API key",
                                                secret=True)
                    if value:
                        config.set_anthropic_api_key(value)
                        continue
                if err is e:
                    raise
                raise err from e
        db.finish_run(run_id, "completed", final)
        await events.emit(run_id, {"type": "done", "text": final})
        if conversation_id:
            title = await ensure_title(conversation_id, user_message)
            if title:
                await events.emit(run_id, {"type": "conversation_title",
                                           "conversation_id": conversation_id, "title": title})
        await update_summary(conversation_id, user_message, final)
    except asyncio.CancelledError:
        db.finish_run(run_id, "cancelled", "")
        await events.emit(run_id, {"type": "cancelled", "message": "Stopped by user."})
        raise
    except Exception as e:  # noqa: BLE001
        err = e if isinstance(e, AgentError) else classify_error(e)
        db.finish_run(run_id, "error", str(err))
        # 'message' is what the UI shows (and the voice speaks) — keep it human;
        # the raw exception rides along in 'detail' for debugging.
        await events.emit(run_id, {"type": "error", "message": suggest_action(err),
                                   "detail": str(err)})
    finally:
        await events.emit(run_id, {"type": "stream_end"})
