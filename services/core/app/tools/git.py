"""Git tools. Higher-level than raw shell so the classifier can reason about
intent (branch vs commit vs push vs PR) instead of parsing command strings.

All of these run inside the workspace and go through the permission guard like
any other tool. `gh` (GitHub CLI) is used for PRs if installed; if not, the tool
returns a helpful message instead of failing hard.
"""
import subprocess
from pathlib import Path

from ..guards.path_jail import PathJailError, resolve_in_jail

TIMEOUT = 60


def _run(args: list[str], workspace: Path) -> str:
    try:
        proc = subprocess.run(
            args, cwd=str(workspace), capture_output=True, text=True, timeout=TIMEOUT
        )
    except FileNotFoundError:
        return f"exit_code=127\nERROR: '{args[0]}' is not installed."
    except subprocess.TimeoutExpired:
        return f"ERROR: '{' '.join(args)}' timed out after {TIMEOUT}s"
    out = (proc.stdout or "") + (proc.stderr or "")
    return f"exit_code={proc.returncode}\n{out[:15000]}"


def git_status(workspace: Path) -> str:
    return _run(["git", "status", "--short", "--branch"], workspace)


def git_diff(workspace: Path, staged: bool = False) -> str:
    args = ["git", "diff"] + (["--staged"] if staged else [])
    return _run(args, workspace)


def git_create_branch(workspace: Path, name: str) -> str:
    return _run(["git", "checkout", "-b", name], workspace)


def git_add(workspace: Path, paths: str = ".") -> str:
    """Staging is fenced like any write: no git flags smuggled as paths, and
    every path must resolve inside the write jail — git happily stages content
    from anywhere the repo can reach, so it gets the same fence as write_file."""
    tokens = paths.split() or ["."]
    for t in tokens:
        if t.startswith("-"):
            return f"BLOCKED: '{t}' looks like a git flag, not a path."
        try:
            resolve_in_jail(t, workspace)
        except PathJailError as e:
            return f"BLOCKED: {e}"
    # `--` stops git from interpreting anything that follows as an option.
    return _run(["git", "add", "--"] + tokens, workspace)


PROTECTED = {"main", "master", "production", "prod", "release", "develop"}


def git_current_branch(workspace: Path) -> str:
    return _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], workspace)


def _current_branch_name(workspace: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(workspace), capture_output=True, text=True,
    )
    return (proc.stdout or "").strip()


def git_commit(workspace: Path, message: str) -> str:
    # Belt-and-braces: never commit straight onto a protected branch.
    branch = _current_branch_name(workspace).lower()
    if branch in PROTECTED:
        return (
            f"BLOCKED: you are on protected branch '{branch}'. "
            "Create a feature branch first with git_create_branch."
        )
    return _run(["git", "commit", "-m", message], workspace)


def git_push(workspace: Path, branch: str) -> str:
    # Always set upstream for a feature branch; never force.
    return _run(["git", "push", "-u", "origin", branch], workspace)


def gh_create_pr(workspace: Path, title: str, body: str, base: str = "main") -> str:
    return _run(
        ["gh", "pr", "create", "--title", title, "--body", body, "--base", base],
        workspace,
    )
