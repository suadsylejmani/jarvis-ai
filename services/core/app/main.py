"""Jarvis local service — FastAPI.

Endpoints:
  POST /api/chat                 start a Coding-agent run, returns {run_id}
  GET  /api/events/{run_id}      SSE stream of agent events
  POST /api/approvals/{id}       {"decision": "approved"|"rejected"}
  GET  /api/runs/{run_id}/audit  redacted tool-call log
  GET  /api/health
"""
import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, Response, JSONResponse
from pydantic import BaseModel, Field

import asyncio as _asyncio
from . import config, db, events, http_client, voice, news
from .tools import shell as _shell
from .config import DEFAULT_WORKSPACE, CORS_ORIGINS
from .agents.definitions import VALID_AGENTS
from .guards.path_jail import is_in_jail
from .routing.models import resolve
from .agents.coding import run_coding_agent
from .agents.errors import classify_error, suggest_action
from .agents.security import run_security_review
from .agents.orchestrator import run_orchestrator

app = FastAPI(title="Jarvis Core")

# --- background run supervision ------------------------------------------------
RUNS: dict[str, asyncio.Task] = {}


def _spawn_run(run_id: str, coro) -> None:
    """Track the agent task so /api/runs/{id}/cancel can stop it, and make sure
    an unhandled crash still finishes the run and ends the SSE stream (the
    entrypoints handle their own errors — this is the net under them)."""
    task = asyncio.create_task(coro)
    RUNS[run_id] = task

    def _done(t: asyncio.Task) -> None:
        RUNS.pop(run_id, None)
        if t.cancelled():
            return  # the entrypoint's CancelledError handler finished the run
        exc = t.exception()
        if exc is not None:
            db.finish_run(run_id, "error", str(exc))
            asyncio.get_event_loop().create_task(_emit_failure(run_id, exc))

    task.add_done_callback(_done)


async def _emit_failure(run_id: str, exc: BaseException) -> None:
    err = classify_error(exc if isinstance(exc, Exception) else Exception(str(exc)))
    await events.emit(run_id, {"type": "error", "message": suggest_action(err),
                               "detail": str(exc)})
    await events.emit(run_id, {"type": "stream_end"})

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    db.init_db()
    DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)
    # Runs left 'running' by a dead process: close them out in the replay log
    # so a reconnecting client gets a clean end instead of waiting forever.
    for rid in db.interrupt_running_runs():
        db.log_event(rid, json.dumps({
            "type": "error", "message": "Jarvis restarted while this run was active.",
            "detail": "interrupted by restart"}))
        db.log_event(rid, json.dumps({"type": "stream_end"}))


@app.on_event("shutdown")
async def _shutdown() -> None:
    # Stop live agent runs cleanly — their CancelledError handlers mark each run
    # 'cancelled' and close out its SSE stream — then release the HTTP pool.
    for task in list(RUNS.values()):
        task.cancel()
    if RUNS:
        await asyncio.gather(*RUNS.values(), return_exceptions=True)
    await http_client.aclose()


@app.on_event("startup")
async def _startup_mcp() -> None:
    # Connect to any configured MCP servers (Figma, …). Non-fatal if absent/off.
    try:
        from .mcp_client import manager
        from .config import MCP_SERVERS
        await manager.discover_all(MCP_SERVERS)
    except Exception as e:  # noqa: BLE001
        print(f"[mcp] startup skipped: {e}")


class ChatRequest(BaseModel):
    message: str
    workspace: str | None = None
    agent: str = "orchestrator"  # "orchestrator" | "coding" | "security"
    conversation_id: str | None = None


class ApprovalDecision(BaseModel):
    # NOT a Literal: this channel also carries free-text ask_user answers and
    # request_input values. The cap just keeps a runaway payload out of the bus.
    decision: str = Field(max_length=20000)


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "key_configured": bool(config.ANTHROPIC_API_KEY),
        "voice": {
            "stt": bool(config.OPENAI_API_KEY),
            "tts": bool(config.ELEVENLABS_API_KEY and config.ELEVENLABS_VOICE_ID),
        },
        "default_workspace": str(DEFAULT_WORKSPACE),
    }


class TTSRequest(BaseModel):
    text: str


@app.get("/api/wake")
async def wake() -> dict:
    """Time-of-day greeting + live AI briefing (Hacker News + GitHub)."""
    return await news.wake_briefing()


@app.post("/api/realtime/token")
async def realtime_token() -> dict:
    """Mint a short-lived OpenAI Realtime token for the browser (STT)."""
    try:
        return await voice.mint_realtime_token()
    except voice.VoiceConfigError as e:
        return {"error": str(e)}


@app.post("/api/tts")
async def tts(req: TTSRequest):
    """Return ElevenLabs audio for the given text (or a JSON error)."""
    try:
        data = await voice.tts_bytes(req.text)
        return Response(content=data, media_type="audio/mpeg")
    except voice.VoiceConfigError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict:
    workspace = Path(req.workspace).expanduser() if req.workspace else DEFAULT_WORKSPACE
    if not is_in_jail(str(workspace), workspace):
        return {"error": f"Workspace {workspace} is outside the allowlist."}
    workspace.mkdir(parents=True, exist_ok=True)

    if req.agent == "security":
        run_id = db.create_run("security", resolve("security", "final_review"), req.message)
        _spawn_run(run_id, run_security_review(run_id, req.message, workspace))
        return {"run_id": run_id}
    if req.agent == "coding":
        run_id = db.create_run("coding", resolve("coding"), req.message)
        _spawn_run(run_id, run_coding_agent(run_id, req.message, workspace))
        return {"run_id": run_id}

    # orchestrator (default) — conversation-aware
    cid = req.conversation_id
    if not cid:
        cid = db.create_conversation(req.message[:60] or "New conversation")
    run_id = db.create_run("orchestrator", resolve("orchestrator"), req.message,
                           conversation_id=cid)
    _spawn_run(run_id, run_orchestrator(run_id, req.message, workspace, conversation_id=cid))
    return {"run_id": run_id, "conversation_id": cid}


@app.get("/api/conversations")
def conversations() -> dict:
    return {"conversations": db.list_conversations()}


@app.get("/api/conversations/{cid}")
def conversation(cid: str) -> dict:
    conv = db.get_conversation(cid)
    return conv or {"error": "not found"}


@app.get("/api/conversations/{cid}/timeline")
def conversation_timeline(cid: str) -> dict:
    return {"timeline": db.conversation_timeline(cid)}


@app.get("/api/events/{run_id}")
async def stream_events(run_id: str, request: Request) -> StreamingResponse:
    # Persisted events carry an SSE `id:`, so on reconnect the browser sends
    # Last-Event-ID automatically and we replay everything it missed from the
    # DB log before resuming the live feed.
    try:
        after = int(request.headers.get("last-event-id") or 0)
    except ValueError:
        after = 0

    async def gen():
        yield f"data: {json.dumps({'type': 'connected', 'run_id': run_id})}\n\n"
        events.flush_queue(run_id)  # history comes from the log, not the buffer
        sent = after
        for row in db.events_after(run_id, after):
            sent = row["seq"]
            yield f"id: {row['seq']}\ndata: {row['payload']}\n\n"
            if json.loads(row["payload"]).get("type") == "stream_end":
                events.close_run(run_id)
                return
        queue = events.get_queue(run_id)
        while True:
            seq, payload = await queue.get()
            if seq is not None:
                if seq <= sent:
                    continue  # already replayed from the log
                sent = seq
                yield f"id: {seq}\ndata: {payload}\n\n"
            else:
                yield f"data: {payload}\n\n"
            if json.loads(payload).get("type") == "stream_end":
                events.close_run(run_id)
                return

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/approvals/{approval_id}")
async def decide(approval_id: str, body: ApprovalDecision) -> dict:
    ok = events.resolve_approval(approval_id, body.decision)
    return {"resolved": ok}


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str) -> dict:
    """Stop a live run. The agent task unwinds with CancelledError; its handler
    marks the run cancelled and ends the SSE stream."""
    task = RUNS.get(run_id)
    if not task or task.done():
        return {"cancelled": False, "reason": "not running"}
    task.cancel()
    return {"cancelled": True}


class TerminalRun(BaseModel):
    id: str
    command: str
    workspace: str | None = None


@app.post("/api/terminal/run")
async def terminal_run(req: TerminalRun) -> dict:
    """Run a human-approved command (the user clicked Run in the terminal window)
    and feed its output back to the waiting agent. Not guarded — the human is the
    gate here — but fully logged."""
    ws = Path(req.workspace).expanduser() if req.workspace else DEFAULT_WORKSPACE
    output = await _asyncio.to_thread(_shell.run_command, req.command, ws)
    db.log_tool_call("manual-terminal", "terminal", {"command": req.command},
                     "MANUAL", str(ws), output)
    events.resolve_approval(req.id, output)  # unblock the agent with the result
    return {"output": output}


@app.get("/api/runs")
def runs(limit: int = 50) -> dict:
    """Recent top-level runs with cost — the runs dashboard's data source."""
    return {"runs": db.list_runs(min(max(limit, 1), 200))}


@app.get("/api/runs/{run_id}/audit")
def audit(run_id: str) -> dict:
    return {"tool_calls": db.tool_calls_for_run(run_id)}


@app.get("/api/runs/{run_id}/summary")
def summary(run_id: str) -> dict:
    """Cost + per-agent breakdown for an orchestrated run and its child runs."""
    return db.run_summary(run_id)


@app.get("/api/memory")
def memory(scope: str | None = None) -> dict:
    return {"memories": db.mem_list(scope)}


class SettingsUpdate(BaseModel):
    anthropic_api_key: str | None = Field(default=None, max_length=500)
    openai_api_key: str | None = Field(default=None, max_length=500)
    elevenlabs_api_key: str | None = Field(default=None, max_length=500)
    elevenlabs_voice_id: str | None = Field(default=None, max_length=100)
    sdk_agents: list[str] | None = None


def _masked_settings() -> dict:
    def mask(v: str) -> str:
        return f"…{v[-4:]}" if v else ""
    return {
        "anthropic_api_key": mask(config.ANTHROPIC_API_KEY),
        "openai_api_key": mask(config.OPENAI_API_KEY),
        "elevenlabs_api_key": mask(config.ELEVENLABS_API_KEY),
        "elevenlabs_voice_id": config.ELEVENLABS_VOICE_ID,
        "sdk_agents": sorted(config.SDK_AGENTS),
        "sdk_candidates": sorted(VALID_AGENTS | {"orchestrator"}),
        "workspace": str(DEFAULT_WORKSPACE),
    }


@app.get("/api/settings")
def get_settings() -> dict:
    return _masked_settings()


@app.post("/api/settings")
def post_settings(body: SettingsUpdate) -> dict:
    changes = body.model_dump()
    # Blank secret inputs mean "keep the current value", not "erase it".
    for k in ("anthropic_api_key", "openai_api_key",
              "elevenlabs_api_key", "elevenlabs_voice_id"):
        if changes.get(k) == "":
            changes[k] = None
    config.update_settings(changes)
    return _masked_settings()
