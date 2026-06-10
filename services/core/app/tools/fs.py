"""Filesystem tools. Paths are ALREADY validated by the permission guard
(resolved_path), so these receive a trusted absolute path."""
import re
from pathlib import Path

from ..guards.classifier import is_sensitive_path

MAX_READ_BYTES = 200_000
MAX_SEARCH_MATCHES = 100
_SKIP_DIRS = {".git", "node_modules", ".venv", ".next", "__pycache__",
              "dist", "build", ".turbo"}


def read_file(resolved_path: str) -> str:
    p = Path(resolved_path)
    if not p.exists():
        return f"ERROR: file does not exist: {resolved_path}"
    if p.is_dir():
        return f"ERROR: path is a directory, use list_dir: {resolved_path}"
    data = p.read_bytes()[:MAX_READ_BYTES]
    return data.decode("utf-8", errors="replace")


def write_file(resolved_path: str, content: str) -> str:
    p = Path(resolved_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {resolved_path}"


def edit_file(resolved_path: str, old_string: str, new_string: str) -> str:
    """Replace ONE exact occurrence — the surgical alternative to rewriting the
    whole file with write_file. Requires uniqueness so a sloppy match can't
    silently change the wrong place."""
    p = Path(resolved_path)
    if not p.exists():
        return f"ERROR: file does not exist: {resolved_path}"
    if p.is_dir():
        return f"ERROR: path is a directory: {resolved_path}"
    if not old_string:
        return "ERROR: old_string is empty."
    text = p.read_text(encoding="utf-8", errors="replace")
    n = text.count(old_string)
    if n == 0:
        return ("ERROR: old_string not found in file "
                "(it must match exactly, including whitespace).")
    if n > 1:
        return f"ERROR: old_string matches {n} times — add context to make it unique."
    line = text[:text.index(old_string)].count("\n") + 1
    p.write_text(text.replace(old_string, new_string, 1), encoding="utf-8")
    return f"Edited {resolved_path} at line {line}."


def search_files(resolved_path: str, pattern: str, glob: str = "") -> str:
    """Regex search under a directory (or in one file). Skips vendored dirs,
    binaries, oversized and sensitive files; output capped at MAX_SEARCH_MATCHES."""
    p = Path(resolved_path)
    if not p.exists():
        return f"ERROR: does not exist: {resolved_path}"
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return f"ERROR: bad regex: {e}"
    files = [p] if p.is_file() else sorted(
        f for f in p.rglob(glob or "*")
        if f.is_file() and not any(part in _SKIP_DIRS for part in f.parts))
    out: list[str] = []
    for f in files:
        if is_sensitive_path(str(f)):
            continue
        try:
            if f.stat().st_size > MAX_READ_BYTES:
                continue
            text = f.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if "\x00" in text[:1024]:
            continue  # binary
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                out.append(f"{f}:{i}: {line.strip()[:200]}")
                if len(out) >= MAX_SEARCH_MATCHES:
                    out.append(f"(capped at {MAX_SEARCH_MATCHES} matches — narrow the pattern)")
                    return "\n".join(out)
    return "\n".join(out) or "(no matches)"


def list_dir(resolved_path: str) -> str:
    p = Path(resolved_path)
    if not p.exists():
        return f"ERROR: does not exist: {resolved_path}"
    if p.is_file():
        return resolved_path
    entries = sorted(p.iterdir(), key=lambda e: (e.is_file(), e.name))
    lines = [f"{'d' if e.is_dir() else 'f'}  {e.name}" for e in entries]
    return "\n".join(lines) or "(empty)"
