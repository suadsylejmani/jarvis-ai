"""Path jail — the first and most important guard.

Resolves symlinks (realpath) and asserts the target is inside an allowlisted
root. Must run BEFORE any filesystem operation. Rejects traversal and symlink
escapes.
"""
from pathlib import Path
from ..config import ALLOWLIST_ROOTS, READ_ROOTS, WRITE_ROOTS


class PathJailError(Exception):
    pass


def resolve_in_roots(path: str, workspace: Path, roots: list[Path]) -> Path:
    """Resolve `path` (absolute or relative to workspace) and verify it sits inside
    one of `roots`. Returns the resolved absolute Path or raises."""
    p = Path(path)
    if not p.is_absolute():
        p = workspace / p
    # resolve() follows symlinks and normalises .. — this is what defeats escapes.
    resolved = p.resolve()
    for root in roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise PathJailError(
        f"Path '{resolved}' is outside the allowed roots {[str(r) for r in roots]}"
    )


def resolve_in_jail(path: str, workspace: Path) -> Path:
    """Default (write) jail — restricted to the sandbox."""
    return resolve_in_roots(path, workspace, WRITE_ROOTS)


def is_in_jail(path: str, workspace: Path) -> bool:
    try:
        resolve_in_jail(path, workspace)
        return True
    except PathJailError:
        return False
