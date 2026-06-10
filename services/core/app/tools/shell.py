"""Shell tool. Commands are already classified by the guard (DENY commands
never reach here). Runs inside the workspace with a timeout, output captured
and redacted by the caller."""
import subprocess
from pathlib import Path

TIMEOUT = 120


def run_command(command: str, workspace: Path) -> str:
    try:
        proc = subprocess.run(
            command, shell=True, cwd=str(workspace),
            capture_output=True, text=True, timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {TIMEOUT}s"
    out = (proc.stdout or "") + (proc.stderr or "")
    return f"exit_code={proc.returncode}\n{out[:15000]}"
