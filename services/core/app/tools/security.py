"""Deterministic security scanners (no LLM — fast, free, reliable).

These produce the raw signal the Security agent reasons over. Each returns a
human-readable string with severity tags. They only READ the workspace and never
dump .env contents (existence/gitignore status is checked by metadata only).
"""
import json
import os
import re
import subprocess
from pathlib import Path

SKIP_DIRS = {
    "node_modules", ".git", ".next", "dist", "build", ".venv", "__pycache__",
    "coverage", ".turbo", ".cache", "out", ".vercel",
}
TEXT_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".env",
            ".yml", ".yaml", ".py", ".rb", ".go", ".php", ".sh", ".txt", ".md"}
MAX_FILE = 1_000_000
TIMEOUT = 60

# (name, compiled regex) — detection, with location.
SECRET_PATTERNS = [
    ("Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9]{20,}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("Slack token", re.compile(r"xox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("Stripe key", re.compile(r"sk_live_[0-9A-Za-z]{20,}")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Generic secret assignment",
     re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token|access[_-]?key)"
                r"\s*[:=]\s*['\"][^'\"]{12,}['\"]")),
]


def _walk_files(workspace: Path):
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(root) / f
            yield p


def _mask(s: str) -> str:
    return (s[:4] + "***" + s[-2:]) if len(s) > 8 else "***"


def scan_secrets(workspace: Path) -> str:
    """Regex secret scan. Uses gitleaks if installed, else a built-in walk."""
    gl = subprocess.run(["which", "gitleaks"], capture_output=True, text=True)
    if gl.returncode == 0:
        proc = subprocess.run(
            ["gitleaks", "detect", "--no-banner", "--redact", "-f", "json", "-r", "/dev/stdout"],
            cwd=str(workspace), capture_output=True, text=True, timeout=TIMEOUT,
        )
        try:
            findings = json.loads(proc.stdout or "[]")
            if not findings:
                return "secrets: CLEAN (gitleaks found nothing)."
            lines = [f"[CRITICAL] {f.get('RuleID')} in {f.get('File')}:{f.get('StartLine')}"
                     for f in findings[:50]]
            return f"secrets: {len(findings)} finding(s) via gitleaks\n" + "\n".join(lines)
        except json.JSONDecodeError:
            pass  # fall through to built-in

    findings = []
    for p in _walk_files(workspace):
        if p.name.startswith(".env"):  # never read env contents here
            continue
        if p.suffix and p.suffix not in TEXT_EXT:
            continue
        try:
            if p.stat().st_size > MAX_FILE:
                continue
            text = p.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, rx in SECRET_PATTERNS:
                m = rx.search(line)
                if m:
                    rel = p.relative_to(workspace)
                    findings.append(f"[HIGH] {name}: {rel}:{lineno}  ({_mask(m.group(0))})")
                    if len(findings) >= 50:
                        break
    if not findings:
        return "secrets: CLEAN (built-in scanner found no hardcoded secrets)."
    return f"secrets: {len(findings)} potential finding(s)\n" + "\n".join(findings)


def _git(args: list[str], workspace: Path) -> str:
    try:
        return subprocess.run(["git"] + args, cwd=str(workspace),
                              capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def check_env_safety(workspace: Path) -> str:
    out = []
    gitignore = workspace / ".gitignore"
    ignored = gitignore.read_text("utf-8", errors="ignore") if gitignore.exists() else ""
    env_ignored = bool(re.search(r"^\s*\.env", ignored, re.M))

    env_files = [p for p in workspace.glob(".env*") if p.name != ".env.example"]
    if env_files and not env_ignored:
        out.append(f"[HIGH] .env present but '.env' not in .gitignore: "
                   f"{[p.name for p in env_files]}")

    tracked = _git(["ls-files"], workspace)
    tracked_env = [l for l in tracked.splitlines()
                   if re.search(r"(^|/)\.env", l) and not l.endswith(".example")]
    if tracked_env:
        out.append(f"[CRITICAL] .env file(s) tracked by git: {tracked_env}")

    # NEXT_PUBLIC_ vars that look like secrets are shipped to the browser.
    for p in _walk_files(workspace):
        if p.suffix not in {".ts", ".tsx", ".js", ".jsx", ".env", ".local"} and not p.name.startswith(".env"):
            continue
        try:
            text = p.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if re.search(r"NEXT_PUBLIC_\w*(SECRET|KEY|TOKEN|PASSWORD|PRIVATE)", line, re.I):
                # Skip obviously-public keys (publishable/anon) which are fine client-side.
                if re.search(r"(PUBLISHABLE|ANON|CLIENT_ID)", line, re.I):
                    continue
                out.append(f"[HIGH] Secret-looking NEXT_PUBLIC_ var (exposed to client): "
                           f"{p.relative_to(workspace)}:{lineno}")

    return "env: SAFE (no obvious env exposure)." if not out else "env:\n" + "\n".join(out)


AUTH_HINTS = re.compile(
    r"getServerSession|unstable_getServerSession|\bauth\(|getToken|currentUser|"
    r"requireAuth|getAuth|clerk|supabase\.auth|verify(Token|Jwt|Session)|"
    r"withApiAuth|getSession|isAuthenticated|session\b|middleware",
    re.I,
)


def check_route_protection(workspace: Path) -> str:
    out = []
    candidates = []
    for p in _walk_files(workspace):
        rel = str(p.relative_to(workspace))
        if re.search(r"app/.*route\.(ts|tsx|js|mjs)$", rel) or re.search(r"pages/api/.*\.(ts|js)$", rel):
            candidates.append(p)

    for p in candidates:
        try:
            text = p.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        methods = set(re.findall(
            r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)", text))
        methods |= set(re.findall(
            r"export\s+const\s+(GET|POST|PUT|PATCH|DELETE)\s*=", text))
        mutating = methods & {"POST", "PUT", "PATCH", "DELETE"}
        has_auth = bool(AUTH_HINTS.search(text))
        if mutating and not has_auth:
            out.append(f"[HIGH] {p.relative_to(workspace)}: mutating route "
                       f"{sorted(mutating)} with no visible auth check (heuristic — verify).")

    if not candidates:
        return "routes: no Next.js API routes found."
    return ("routes: scanned {} route file(s); no obviously-unprotected mutations."
            .format(len(candidates)) if not out else "routes:\n" + "\n".join(out))


def audit_dependencies(workspace: Path) -> str:
    if not (workspace / "package.json").exists():
        return "deps: no package.json — skipped."
    if (workspace / "pnpm-lock.yaml").exists():
        pm = ["pnpm", "audit", "--json"]
    elif (workspace / "yarn.lock").exists():
        pm = ["yarn", "npm", "audit", "--json"]
    else:
        pm = ["npm", "audit", "--json"]
    try:
        proc = subprocess.run(pm, cwd=str(workspace), capture_output=True,
                              text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        return f"deps: '{pm[0]}' not installed — skipped."
    except subprocess.TimeoutExpired:
        return "deps: audit timed out (needs network/lockfile)."
    try:
        data = json.loads(proc.stdout or "{}")
        vulns = data.get("metadata", {}).get("vulnerabilities") or data.get("vulnerabilities")
        if isinstance(vulns, dict):
            total = sum(v for v in vulns.values() if isinstance(v, int))
            crit = vulns.get("critical", 0)
            high = vulns.get("high", 0)
            sev = "CRITICAL" if crit else "HIGH" if high else "INFO"
            return (f"deps: [{sev}] {total} vuln(s) — critical={crit} high={high} "
                    f"moderate={vulns.get('moderate', 0)} low={vulns.get('low', 0)}")
        return "deps: audit ran; could not parse vulnerability summary."
    except json.JSONDecodeError:
        return f"deps: audit produced non-JSON output (exit={proc.returncode})."


def run_all(workspace: Path) -> dict:
    return {
        "scan_secrets": scan_secrets(workspace),
        "check_env_safety": check_env_safety(workspace),
        "check_route_protection": check_route_protection(workspace),
        "audit_dependencies": audit_dependencies(workspace),
    }
