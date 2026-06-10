"""Conversation memory (hybrid: rolling summary + recent verbatim turns).

build_context()  -> a short preamble injected into the orchestrator's system
                    prompt so it never loses the thread.
update_summary() -> after each turn, cheaply (Haiku) fold the new turn into a
                    rolling summary so old turns don't bloat context/cost.
"""
from anthropic import AsyncAnthropic

from . import config, db
from .routing.models import resolve, HAIKU

RECENT_TURNS = 4
CONTEXT_BUDGET = 100_000  # tokens per session before Jarvis offers to fork/compact


def build_context(conversation_id: str | None) -> str:
    if not conversation_id:
        return ""
    conv = db.get_conversation(conversation_id)
    if not conv:
        return ""
    parts = [f"[Active conversation: {conv['title']}]"]
    if conv.get("summary"):
        parts.append(f"Summary so far:\n{conv['summary']}")
    turns = db.conversation_recent_turns(conversation_id, RECENT_TURNS)
    if turns:
        parts.append("Recent turns:")
        for t in turns:
            u = (t.get("input_summary") or "").strip()
            a = (t.get("output_summary") or "").strip()
            if u:
                parts.append(f"- User: {u}")
            if a:
                parts.append(f"  Jarvis: {a[:400]}")
    used = db.conversation_token_total(conversation_id)
    parts.append(f"Context budget: ~{used} / {CONTEXT_BUDGET} tokens used this session.")
    if used >= CONTEXT_BUDGET:
        parts.append("CONTEXT BUDGET REACHED — proactively ask the user (ask_user) whether to "
                     "continue in a fresh session; if yes, call fork_conversation.")
    parts.append("Continue this conversation with full awareness of the above.")
    return "\n".join(parts)


async def ensure_title(conversation_id: str, first_msg: str) -> str | None:
    """On a conversation's first turn, generate a short Title-Case session name."""
    conv = db.get_conversation(conversation_id)
    if not conv:
        return None
    if len(db.conversation_recent_turns(conversation_id, 3)) > 1:
        return None  # only title once, on the first turn
    prompt = (f"Give a 3-6 word Title Case name (no quotes, no trailing punctuation) for a "
              f"work session that begins with this request:\n\n{first_msg}\n\nTitle:")
    try:
        client = AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)
        resp = await client.messages.create(
            model=HAIKU, max_tokens=30, messages=[{"role": "user", "content": prompt}],
        )
        title = "".join(b.text for b in resp.content if b.type == "text").strip().strip('"')
        title = title.splitlines()[0][:60] if title else ""
        if title:
            db.update_conversation(conversation_id, title=title)
            return title
    except Exception:  # noqa: BLE001
        pass
    return None


async def update_summary(conversation_id: str, user_msg: str, assistant_msg: str) -> None:
    if not conversation_id:
        return
    conv = db.get_conversation(conversation_id)
    if not conv:
        return
    prev = conv.get("summary") or "(none yet)"
    prompt = (
        f"You maintain a running summary of a software project conversation.\n\n"
        f"Existing summary:\n{prev}\n\n"
        f"New turn:\nUser: {user_msg}\nJarvis: {assistant_msg}\n\n"
        f"Return an updated summary as 4-8 short bullet points capturing: the "
        f"project/feature, key decisions, current task, and open items. Be terse."
    )
    try:
        client = AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)
        resp = await client.messages.create(
            model=resolve("memory") or HAIKU, max_tokens=600,
            messages=[{"role": "user", "content": prompt}],
        )
        summary = "".join(b.text for b in resp.content if b.type == "text").strip()
        if summary:
            db.update_conversation(conversation_id, summary=summary)
    except Exception:  # noqa: BLE001 — summary is best-effort, never break the turn
        pass
