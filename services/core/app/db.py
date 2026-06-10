"""Thin SQLite layer (stdlib only). Single-user, local file. Swap to Turso later
by changing the connection — the schema and queries stay identical."""
import sqlite3
import json
import time
import uuid
from .config import DB_PATH, DATA_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS project (
  id TEXT PRIMARY KEY, name TEXT, root_path TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS run (
  id TEXT PRIMARY KEY, project_id TEXT, parent_run_id TEXT, agent_type TEXT,
  model TEXT, status TEXT, input_summary TEXT, output_summary TEXT,
  started_at REAL, ended_at REAL
);
CREATE TABLE IF NOT EXISTS memory (
  id TEXT PRIMARY KEY, scope TEXT, kind TEXT, key TEXT, value TEXT, updated_at REAL
);
CREATE TABLE IF NOT EXISTS conversation (
  id TEXT PRIMARY KEY, title TEXT, project TEXT, summary TEXT, status TEXT,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS message (
  id TEXT PRIMARY KEY, run_id TEXT, role TEXT, content TEXT,
  token_in INTEGER, token_out INTEGER, created_at REAL
);
CREATE TABLE IF NOT EXISTS tool_call (
  id TEXT PRIMARY KEY, run_id TEXT, tool_name TEXT, args_redacted TEXT,
  decision TEXT, path TEXT, result_summary TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS approval (
  id TEXT PRIMARY KEY, run_id TEXT, action_type TEXT, payload TEXT,
  risk_level TEXT, status TEXT, requested_at REAL, decided_at REAL
);
CREATE TABLE IF NOT EXISTS model_usage (
  id TEXT PRIMARY KEY, run_id TEXT, model TEXT,
  token_in INTEGER, token_out INTEGER, created_at REAL
);
CREATE TABLE IF NOT EXISTS event (
  run_id TEXT, seq INTEGER, payload TEXT, created_at REAL,
  PRIMARY KEY (run_id, seq)
);
"""

EVENT_RETENTION_DAYS = 7


def _conn() -> sqlite3.Connection:
    # timeout = SQLite busy timeout: parallel agents write concurrently, so a
    # writer must wait for the lock instead of failing with SQLITE_BUSY.
    c = sqlite3.connect(DB_PATH, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _conn() as c:
        # WAL lets readers proceed while a writer commits (persists on the file,
        # so setting it once at init covers every later connection).
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        # Idempotent migrations for DBs created before later MVPs.
        for col in ("parent_run_id TEXT", "conversation_id TEXT"):
            try:
                c.execute(f"ALTER TABLE run ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # column already exists
        c.execute("DELETE FROM event WHERE created_at < ?",
                  (time.time() - EVENT_RETENTION_DAYS * 86400,))


def _id() -> str:
    return uuid.uuid4().hex


# --- writes ------------------------------------------------------------------
def create_run(agent_type: str, model: str, input_summary: str,
               parent_run_id: str | None = None,
               conversation_id: str | None = None) -> str:
    rid = _id()
    with _conn() as c:
        c.execute(
            "INSERT INTO run (id, parent_run_id, conversation_id, agent_type, model,"
            " status, input_summary, started_at) VALUES (?,?,?,?,?,?,?,?)",
            (rid, parent_run_id, conversation_id, agent_type, model, "running",
             input_summary[:500], time.time()),
        )
    return rid


def interrupt_running_runs() -> list[str]:
    """Mark runs orphaned by a dead process as interrupted; returns their ids."""
    with _conn() as c:
        ids = [r["id"] for r in
               c.execute("SELECT id FROM run WHERE status='running'").fetchall()]
        if ids:
            c.execute("UPDATE run SET status='interrupted', ended_at=?"
                      " WHERE status='running'", (time.time(),))
    return ids


def finish_run(run_id: str, status: str, output_summary: str = "") -> None:
    with _conn() as c:
        c.execute(
            "UPDATE run SET status=?, output_summary=?, ended_at=? WHERE id=?",
            (status, output_summary[:2000], time.time(), run_id),
        )


def add_message(run_id: str, role: str, content: str,
                token_in: int = 0, token_out: int = 0) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO message (id, run_id, role, content, token_in, token_out, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (_id(), run_id, role, content[:20000], token_in, token_out, time.time()),
        )


def log_tool_call(run_id: str, tool_name: str, args_redacted: dict,
                  decision: str, path: str, result_summary: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO tool_call (id, run_id, tool_name, args_redacted, decision,"
            " path, result_summary, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (_id(), run_id, tool_name, json.dumps(args_redacted), decision,
             path or "", result_summary[:2000], time.time()),
        )


def create_approval(run_id: str, action_type: str, payload: dict, risk: str) -> str:
    aid = _id()
    with _conn() as c:
        c.execute(
            "INSERT INTO approval (id, run_id, action_type, payload, risk_level,"
            " status, requested_at) VALUES (?,?,?,?,?,?,?)",
            (aid, run_id, action_type, json.dumps(payload), risk, "pending", time.time()),
        )
    return aid


def decide_approval(approval_id: str, status: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE approval SET status=?, decided_at=? WHERE id=?",
            (status, time.time(), approval_id),
        )


def log_usage(run_id: str, model: str, token_in: int, token_out: int) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO model_usage (id, run_id, model, token_in, token_out, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (_id(), run_id, model, token_in, token_out, time.time()),
        )


# --- event replay log (SSE reconnect) ------------------------------------------
def log_event(run_id: str, payload: str) -> int:
    """Append an event to the run's replay log; returns its 1-based seq.
    Only called from the event loop thread (events.emit), so MAX+1 can't
    interleave with itself for the same run."""
    with _conn() as c:
        row = c.execute(
            "SELECT COALESCE(MAX(seq),0)+1 s FROM event WHERE run_id=?", (run_id,)
        ).fetchone()
        seq = int(row["s"])
        c.execute(
            "INSERT INTO event (run_id, seq, payload, created_at) VALUES (?,?,?,?)",
            (run_id, seq, payload, time.time()),
        )
    return seq


def events_after(run_id: str, after_seq: int) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT seq, payload FROM event WHERE run_id=? AND seq>? ORDER BY seq",
            (run_id, after_seq),
        ).fetchall()
    return [dict(r) for r in rows]


# --- memory (MVP 5) ----------------------------------------------------------
def mem_save(scope: str, kind: str, key: str, value: str) -> str:
    with _conn() as c:
        row = c.execute(
            "SELECT id FROM memory WHERE scope=? AND key=?", (scope, key)
        ).fetchone()
        if row:
            c.execute("UPDATE memory SET value=?, kind=?, updated_at=? WHERE id=?",
                      (value[:8000], kind, time.time(), row["id"]))
            return row["id"]
        mid = _id()
        c.execute(
            "INSERT INTO memory (id, scope, kind, key, value, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (mid, scope, kind, key, value[:8000], time.time()),
        )
    return mid


def mem_list(scope: str | None = None) -> list[dict]:
    with _conn() as c:
        if scope:
            rows = c.execute(
                "SELECT scope, kind, key, value FROM memory WHERE scope=?"
                " ORDER BY updated_at DESC LIMIT 100", (scope,)
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT scope, kind, key, value FROM memory"
                " ORDER BY updated_at DESC LIMIT 100"
            ).fetchall()
    return [dict(r) for r in rows]


# --- conversations (context memory) ------------------------------------------
def create_conversation(title: str, project: str = "") -> str:
    cid = _id()
    now = time.time()
    with _conn() as c:
        c.execute(
            "INSERT INTO conversation (id, title, project, summary, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (cid, title[:120], project[:120], "", "active", now, now),
        )
    return cid


def get_conversation(cid: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM conversation WHERE id=?", (cid,)).fetchone()
    return dict(row) if row else None


def list_conversations(limit: int = 50) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT id, title, project, status, updated_at FROM conversation"
            " ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def find_conversation(query: str) -> dict | None:
    """Fuzzy-match a conversation by title or project (for 'go back to X')."""
    like = f"%{query.strip()}%"
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM conversation WHERE title LIKE ? OR project LIKE ?"
            " ORDER BY updated_at DESC LIMIT 1", (like, like),
        ).fetchone()
    return dict(row) if row else None


def update_conversation(cid: str, summary: str | None = None,
                        title: str | None = None, status: str | None = None) -> None:
    sets, vals = ["updated_at=?"], [time.time()]
    if summary is not None: sets.append("summary=?"); vals.append(summary[:6000])
    if title is not None: sets.append("title=?"); vals.append(title[:120])
    if status is not None: sets.append("status=?"); vals.append(status)
    vals.append(cid)
    with _conn() as c:
        c.execute(f"UPDATE conversation SET {', '.join(sets)} WHERE id=?", vals)


def conversation_token_total(cid: str) -> int:
    """Total tokens (in+out) used across a conversation's runs and their agents."""
    with _conn() as c:
        row = c.execute(
            "SELECT COALESCE(SUM(mu.token_in + mu.token_out), 0) t FROM model_usage mu "
            "JOIN run r ON mu.run_id = r.id WHERE r.conversation_id = ?", (cid,)
        ).fetchone()
    return int(row["t"])


def active_runs(exclude_id: str | None = None) -> list[dict]:
    """Currently-running runs + each one's latest tool call (for 'what's working')."""
    with _conn() as c:
        rows = c.execute(
            "SELECT id, agent_type, input_summary FROM run WHERE status='running'"
        ).fetchall()
        out = []
        for r in rows:
            if exclude_id and r["id"] == exclude_id:
                continue
            tc = c.execute(
                "SELECT tool_name FROM tool_call WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
                (r["id"],),
            ).fetchone()
            out.append({
                "agent": r["agent_type"], "task": r["input_summary"] or "",
                "latest": tc["tool_name"] if tc else "thinking",
            })
    return out


def conversation_timeline(cid: str) -> list[dict]:
    """Full team chat for a conversation: every message from the orchestrator and
    each delegated agent, in order, labeled by agent."""
    with _conn() as c:
        rows = c.execute(
            "SELECT m.role, m.content, m.created_at, r.agent_type "
            "FROM message m JOIN run r ON m.run_id = r.id "
            "WHERE r.conversation_id = ? ORDER BY m.created_at", (cid,)
        ).fetchall()
    return [dict(r) for r in rows]


def conversation_recent_turns(cid: str, limit: int = 4) -> list[dict]:
    """Recent top-level (orchestrator) turns, oldest-first, for verbatim context."""
    with _conn() as c:
        rows = c.execute(
            "SELECT input_summary, output_summary FROM run"
            " WHERE conversation_id=? AND parent_run_id IS NULL"
            " ORDER BY started_at DESC LIMIT ?", (cid, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


# --- reads -------------------------------------------------------------------
def tool_calls_for_run(run_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT tool_name, decision, path, result_summary, created_at"
            " FROM tool_call WHERE run_id=? ORDER BY created_at", (run_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def _usage_for_run(c: sqlite3.Connection, run_id: str) -> tuple[int, int]:
    row = c.execute(
        "SELECT COALESCE(SUM(token_in),0) ti, COALESCE(SUM(token_out),0) to_"
        " FROM model_usage WHERE run_id=?", (run_id,)
    ).fetchone()
    return int(row["ti"]), int(row["to_"])


def list_runs(limit: int = 50) -> list[dict]:
    """Recent top-level runs with status, timing, team size, and total cost
    (delegated child runs included) — feeds the runs dashboard."""
    from .routing.models import cost_usd
    with _conn() as c:
        runs = c.execute(
            "SELECT * FROM run WHERE parent_run_id IS NULL"
            " ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in runs:
            usage = c.execute(
                "SELECT model m, COALESCE(SUM(token_in),0) ti,"
                " COALESCE(SUM(token_out),0) to_ FROM model_usage"
                " WHERE run_id=? OR run_id IN (SELECT id FROM run WHERE parent_run_id=?)"
                " GROUP BY model", (r["id"], r["id"]),
            ).fetchall()
            cost = sum(cost_usd(u["m"], u["ti"], u["to_"]) for u in usage)
            children = c.execute(
                "SELECT COUNT(*) n FROM run WHERE parent_run_id=?", (r["id"],)
            ).fetchone()["n"]
            out.append({
                "id": r["id"], "agent_type": r["agent_type"], "status": r["status"],
                "task": (r["input_summary"] or "")[:160],
                "started_at": r["started_at"], "ended_at": r["ended_at"],
                "cost_usd": round(cost, 4), "child_agents": children,
                "conversation_id": r["conversation_id"],
            })
    return out


def run_summary(run_id: str) -> dict:
    """Cost + per-agent breakdown for a run and all its delegated child runs."""
    from .routing.models import cost_usd
    with _conn() as c:
        parent = c.execute("SELECT * FROM run WHERE id=?", (run_id,)).fetchone()
        children = c.execute(
            "SELECT * FROM run WHERE parent_run_id=? ORDER BY started_at", (run_id,)
        ).fetchall()
        all_runs = ([parent] if parent else []) + list(children)

        agents = []
        total = 0.0
        for r in all_runs:
            ti, to = _usage_for_run(c, r["id"])
            cost = cost_usd(r["model"], ti, to)
            total += cost
            n_tools = c.execute(
                "SELECT COUNT(*) n FROM tool_call WHERE run_id=?", (r["id"],)
            ).fetchone()["n"]
            agents.append({
                "agent": r["agent_type"], "model": r["model"], "status": r["status"],
                "tokens_in": ti, "tokens_out": to, "cost_usd": round(cost, 4),
                "tool_calls": n_tools, "is_orchestrator": r["id"] == run_id,
            })
    return {"run_id": run_id, "total_cost_usd": round(total, 4), "agents": agents}
