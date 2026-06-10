"""Event bus (SSE) + approval registry.

Single-process, single-user. The agent runs as a background asyncio task and
pushes events into a per-run queue that the SSE endpoint drains. Every
non-transient event is ALSO appended to the DB replay log (db.log_event) before
it is queued, so a client that reconnects mid-run replays what it missed from
the log (via the SSE Last-Event-ID mechanism) — the queue only carries the live
feed for the currently-connected consumer.

When a CONFIRM action is hit, the guard registers an approval Future and awaits
the human's decision posted from the UI.
"""
import asyncio
import json
from typing import Any

from . import db

# run_id -> queue of (seq | None, payload_json) for the live SSE consumer.
# seq is None for transient events that are not in the replay log.
_queues: dict[str, asyncio.Queue] = {}

# approval_id -> Future[str]  (str decision: "approved"/"rejected"/free text)
_approvals: dict[str, asyncio.Future] = {}

# Streaming deltas are re-derivable from the assistant_text that follows them —
# persisting one row per chunk would bloat the replay log for nothing.
_TRANSIENT = {"assistant_delta"}


def get_queue(run_id: str) -> asyncio.Queue:
    return _queues.setdefault(run_id, asyncio.Queue())


def flush_queue(run_id: str) -> None:
    """Drop buffered live events. A (re)connecting client replays history from
    the DB log instead, so everything buffered here is either already persisted
    or a stale delta whose final text is in the log."""
    q = _queues.get(run_id)
    while q and not q.empty():
        q.get_nowait()


async def emit(run_id: str, event: dict[str, Any]) -> None:
    payload = json.dumps(event)
    # Persist BEFORE queueing: the SSE endpoint flushes the queue and then reads
    # the log, so an event is always delivered from exactly one of the two.
    seq = None if event.get("type") in _TRANSIENT else db.log_event(run_id, payload)
    await get_queue(run_id).put((seq, payload))


def close_run(run_id: str) -> None:
    _queues.pop(run_id, None)


# --- approvals ---------------------------------------------------------------
def register_approval(approval_id: str) -> asyncio.Future:
    fut: asyncio.Future = asyncio.get_event_loop().create_future()
    _approvals[approval_id] = fut
    return fut


def resolve_approval(approval_id: str, decision: str) -> bool:
    fut = _approvals.pop(approval_id, None)
    if fut and not fut.done():
        fut.set_result(decision)
        return True
    return False


def discard_approval(approval_id: str) -> None:
    """Forget a registered approval whose waiter gave up (timeout) — otherwise
    the future leaks in _approvals forever."""
    _approvals.pop(approval_id, None)
