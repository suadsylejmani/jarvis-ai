# Jarvis — MVP 0–5

Personal agentic platform. **MVP 0 proves the safety spine**: an orchestrated Coding
agent that can read/write files and run commands **only** inside an allowlisted folder,
with every risky action gated behind an approval modal and every tool call audited.
**MVP 2 adds voice**: push-to-talk input and spoken responses, browser-native, no keys.
**MVP 3 adds Git/GitHub**: branch → commit → push → open PR, all behind approval gates.
**MVP 4 adds a Security agent**: deterministic scanners → Haiku triage → Opus review.
**MVP 5 adds the Orchestrator + full roster**: Jarvis plans and delegates to 9
specialists, asks you when blocked, and tracks per-agent cost.

> **Python 3.12 or 3.13 only** for the backend venv. Python 3.14 has no pydantic-core
> wheel yet and will try (and fail) to compile Rust. Create the venv with `python3.13`.

```
jarvis/
├─ services/core/   # FastAPI + Anthropic tool-use loop + guards + SQLite
└─ apps/web/        # Next.js chat UI with approval modal
```

## What MVP 0 does
- Type a request → a Coding agent (Sonnet) plans and edits files in a sandbox.
- Reads / lists / safe commands (lint, test, typecheck) run automatically.
- Writes, commits, branches → **pause for your approval** in the UI.
- `.env`, ssh keys, anything outside the allowlist, `rm -rf`, `git push` → **hard denied**.
- Every tool call is logged (redacted) to SQLite.

## Run it

### 1. Backend
```bash
cd services/core
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then add your ANTHROPIC_API_KEY
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend
```bash
cd apps/web
cp .env.local.example .env.local
npm install
npm run dev                 # http://localhost:3000
```

Open http://localhost:3000 and try:
> "Create a file hello.ts that exports a greet(name) function, then run the typecheck."

You'll see the agent ask for approval before writing the file.

## Voice (MVP 2 → upgraded)
**OpenAI Realtime for live STT, Claude stays the brain, ElevenLabs for the voice.**
Speech → text → orchestrator → text → ElevenLabs audio. Keys stay server-side; the
browser gets a short-lived ephemeral OpenAI token only.
- Backend: `app/voice.py` + `POST /api/realtime/token` (ephemeral) and `POST /api/tts`
  (ElevenLabs stream). Requires `OPENAI_API_KEY`, `ELEVENLABS_API_KEY`,
  `ELEVENLABS_VOICE_ID` in `.env`.
- Frontend: `apps/web/app/useRealtimeVoice.ts` — WebRTC mic → Realtime data channel →
  live interim transcript → final transcript handed to the orchestrator; replies voiced
  via `/api/tts`. Barge-in cancels playback when you start talking.
- The earlier browser-only hook is kept at `useVoice.ts` as a no-key fallback.

> ⚠️ The OpenAI Realtime event names + SDP endpoint shift across versions. Two lines in
> `useRealtimeVoice.ts` are marked `// ⚠️ verify` — confirm against
> platform.openai.com/docs/guides/realtime when testing live.

To verify: set the keys, run backend + frontend, open in Chrome, allow the mic, press 🎤
and speak — live transcription appears, the orchestrator runs, and the reply is spoken in
your ElevenLabs voice.

## Git / GitHub (MVP 3)
Structured `git_*` tools are the **only** sanctioned path for git — raw `git push` via
the shell stays hard-denied; the agent must use the structured tools, which the
classifier can reason about.
- **AUTO**: `git_status`, `git_diff`, `git_create_branch`, `git_add` (reversible).
- **CONFIRM**: `git_commit`, `git_push`, `gh_create_pr` (approval modal).
- **DENY**: push to a protected branch (`main`, `master`, `develop`, `release`, …);
  committing while on a protected branch is also blocked at the tool level.
- Opening PRs uses the **`gh` CLI** — install + `gh auth login` once. If `gh` is
  missing the tool returns a clear message instead of crashing.

Typical flow Jarvis follows: `git_create_branch jarvis/feat-x` → implement → verify →
`git_add` → `git_commit` (approve) → `git_push` (approve) → `gh_create_pr` (approve).

## Orchestrator + roster (MVP 5)
Sending a normal message now goes to **Jarvis the Orchestrator** (Opus). It plans,
then delegates to specialists via the `delegate_to_agent` tool and asks you via
`ask_user` when it needs a decision.

**The roster** (`services/core/app/agents/definitions.py`):
`pm`, `architect`, `coding`, `qa`, `security`, `pr_reviewer`, `research`, `devops`,
`memory`. Each = system prompt + model (per routing) + an allowed tool set. **Only
Coding and DevOps can mutate files**; every other agent is read-only.

**How delegation streams**: a delegated agent runs under its own *child run* (for clean
cost/audit attribution) but emits to the orchestrator's SSE channel, so the UI shows
every agent working live with an attribution badge, plus `▸ started` / `✓ finished`
dividers.

**Cost tracking**: every model call is priced (`routing/models.py` `PRICING`,
**verify against current Anthropic pricing**) and rolled up per agent. After a run the
UI shows a cost table; `GET /api/runs/{id}/summary` returns the same data.

**Two new sanctioned tools**: `web_fetch` (Research — the *only* outbound egress,
SSRF-guarded against private/internal hosts) and `memory_save`/`memory_list`
(Memory — DB-backed durable notes).

Agents-as-tools keeps the safety spine intact: a sub-agent's file writes still hit the
same path jail + approval gate. The orchestrator never touches the filesystem itself.

## Claude Agent SDK runner (MVP 6)
The **Coding agent now runs on the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk)**
(`agents/sdk_runner.py`) — Claude Code's agent loop as a library: built-in
Read/Write/Edit/Bash/Glob/Grep tools, automatic prompt caching, and context
compaction. The safety spine is unchanged: every SDK tool call is intercepted by
`can_use_tool`, mapped onto the legacy guard names, and passed through the same
path-jail → classifier → approval-modal → audit pipeline. `request_terminal` /
`request_input` are re-exposed to the SDK agent as in-process MCP tools.

- Rollout is per-agent: `JARVIS_SDK_AGENTS` (default `coding,frontend`); set
  `""` to disable. Agents not rolled out — or any box without the SDK/CLI — use
  the legacy loop automatically.
- Raw `git push` from the SDK agent is routed through the structured `git_push`
  semantics (approval + protected-branch deny); bare `git push` without an
  explicit branch is refused.
- The Frontend agent's Figma MCP server (`data/mcp_servers.json`) is passed to
  the SDK directly; its tools surface as `mcp__figma__*` and flow through the
  same guard (reads AUTO, mutations CONFIRM).

## Security agent (MVP 4)
Click **🛡 Security review** (or send a request with `agent: "security"`). Three phases,
showing the phase-based model routing:
1. **Scan** — deterministic Python scanners (no LLM, no key): hardcoded secrets,
   `.env` safety (committed / un-gitignored / client-exposed `NEXT_PUBLIC_*`),
   unprotected mutating Next.js routes, and `npm/pnpm` dependency vulns.
2. **Triage** — cheap model (Haiku) dedupes and drops noise.
3. **Review** — strong model (Opus) reads the flagged code to confirm real issues,
   assigns severity, proposes fixes, and ends with `VERDICT: SAFE TO MERGE | NEEDS FIXES | BLOCK`.

The Security agent is **read-only** — it cannot write, commit, or run shell. Secrets in
its output are redacted. Optional: install `gitleaks` for stronger secret detection
(the built-in regex scanner is the fallback).

## Safety model (MVP 0)
- **Allowlist roots**: `~/Desktop/jarvis-projects` (edit `app/config.py`).
- **AUTO**: read/list inside allowlist, lint/test/typecheck, git status/diff.
- **CONFIRM** (approval modal): write file, git commit/branch.
- **DENY** (no override): outside allowlist, `.env*`, ssh/aws keys, `rm -rf`, `git push`,
  package installs, migrations, `curl | sh`.

Everything here is intentionally local-only. No deploy.
