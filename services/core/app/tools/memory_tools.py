"""Memory tools (Memory agent). DB-backed key/value notes — project decisions,
conventions, preferences, conversation summaries. Low-risk, internal storage."""
from .. import db


def memory_save(scope: str, kind: str, key: str, value: str) -> str:
    scope = scope or "global"
    kind = kind or "note"
    if not key:
        return "ERROR: key is required."
    db.mem_save(scope, kind, key, value)
    return f"Saved memory [{scope}/{kind}] {key}."


def memory_list(scope: str = "") -> str:
    rows = db.mem_list(scope or None)
    if not rows:
        return "No memories stored."
    return "\n".join(f"[{r['scope']}/{r['kind']}] {r['key']}: {r['value'][:200]}"
                     for r in rows)
