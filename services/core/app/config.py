"""Central configuration. Edit allowlist roots here (or via .env)."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


def _expand(p: str) -> Path:
    return Path(os.path.expanduser(p.strip())).resolve()


# --- Filesystem safety -------------------------------------------------------
_roots_raw = os.getenv("JARVIS_ALLOWLIST_ROOTS", "~/Desktop/jarvis-projects")
ALLOWLIST_ROOTS: list[Path] = [_expand(r) for r in _roots_raw.split(",") if r.strip()]

# WRITES are restricted to the sandbox (testing mode). READS are broader so agents can
# look at your desktop files / codebases — sensitive files (.env, ssh/aws keys) are still
# blocked by the classifier regardless of location.
WRITE_ROOTS: list[Path] = ALLOWLIST_ROOTS
_read_raw = os.getenv("JARVIS_READ_ROOTS", "~")
READ_ROOTS: list[Path] = [_expand(r) for r in _read_raw.split(",") if r.strip()]

DEFAULT_WORKSPACE: Path = _expand(
    os.getenv("JARVIS_DEFAULT_WORKSPACE", "~/Desktop/jarvis-projects/sandbox")
)

# --- API ---------------------------------------------------------------------
def _val(name: str, default: str = "") -> str:
    """Read an env var, stripping whitespace and any leaked inline `# comment`.
    (None of these values legitimately contain '#'.)"""
    return (os.getenv(name, default) or "").split("#", 1)[0].strip()


ANTHROPIC_API_KEY = _val("ANTHROPIC_API_KEY")


def set_anthropic_api_key(value: str) -> None:
    """Apply a key the user provided at runtime (error-driven escalation after
    a 401). Not persisted — update .env to make it survive a restart. Callers
    must read config.ANTHROPIC_API_KEY at call time, not import the name."""
    global ANTHROPIC_API_KEY
    ANTHROPIC_API_KEY = value.strip()

# Voice: OpenAI Realtime for STT (ephemeral tokens), ElevenLabs for TTS.
OPENAI_API_KEY = _val("OPENAI_API_KEY")
OPENAI_REALTIME_MODEL = _val("OPENAI_REALTIME_MODEL", "gpt-realtime")
ELEVENLABS_API_KEY = _val("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = _val("ELEVENLABS_VOICE_ID")
ELEVENLABS_MODEL = _val("ELEVENLABS_MODEL", "eleven_turbo_v2_5")

# --- Storage -----------------------------------------------------------------
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "jarvis.db"

# --- CORS ----------------------------------------------------------------------
CORS_ORIGINS: list[str] = [o.strip() for o in
                           os.getenv("JARVIS_CORS_ORIGINS",
                                     "http://localhost:3000").split(",") if o.strip()]

# --- MCP servers (optional) --------------------------------------------------
# JSON file: {"servers": [{"name": "figma", "transport": "sse",
#   "url": "http://127.0.0.1:3845/sse"}]}. Absent file = no MCP servers (fine).
import json as _json
import re as _re
from urllib.parse import urlparse as _urlparse

_MCP_ALLOWED_HOSTS = {h.strip() for h in
                      os.getenv("JARVIS_MCP_ALLOWED_HOSTS",
                                "localhost,127.0.0.1,::1").split(",") if h.strip()}


def _valid_mcp_server(s) -> bool:
    """Drop malformed/untrusted entries: the server name becomes part of every
    namespaced tool name (name__tool), and URLs must point at hosts the user
    explicitly trusts (local-only by default; extend via JARVIS_MCP_ALLOWED_HOSTS)."""
    if not isinstance(s, dict) or not _re.fullmatch(r"[A-Za-z0-9_-]{1,40}",
                                                    str(s.get("name", ""))):
        return False
    if s.get("transport") == "stdio":
        return bool(s.get("command"))
    u = _urlparse(str(s.get("url", "")))
    return u.scheme in ("http", "https") and (u.hostname or "") in _MCP_ALLOWED_HOSTS


_mcp_path = Path(os.getenv("JARVIS_MCP_CONFIG", str(DATA_DIR / "mcp_servers.json")))
MCP_SERVERS: list[dict] = []
if _mcp_path.exists():
    try:
        _raw_servers = _json.loads(_mcp_path.read_text()).get("servers", [])
    except Exception:  # noqa: BLE001
        _raw_servers = []
    for _s in _raw_servers:
        if _valid_mcp_server(_s):
            MCP_SERVERS.append(_s)
        else:
            _name = _s.get("name") if isinstance(_s, dict) else _s
            print(f"[mcp] dropped invalid/untrusted server entry: {_name!r}")

# --- Approval behaviour ------------------------------------------------------
# Seconds to wait for a human decision before auto-rejecting a CONFIRM action.
APPROVAL_TIMEOUT_SECONDS = 300

# --- Agent SDK rollout (MVP 6) -------------------------------------------------
# Agents that run on the Claude Agent SDK runner (agents/sdk_runner.py) instead of
# the legacy tool loop. Comma list, e.g. "coding,frontend,devops"; set "" to disable.
# Read-only roster agents keep Write/Edit disallowed at the SDK level (sdk_runner).
SDK_AGENTS: set[str] = {a.strip() for a in
                        os.getenv("JARVIS_SDK_AGENTS",
                                  "coding,frontend,devops,qa").split(",")
                        if a.strip()}

# --- UI-managed settings overrides (data/settings.json) -------------------------
# The Settings page persists here — never to .env, which Jarvis must not rewrite.
# Values override the env-derived defaults above. Secrets are masked in the API's
# GET view; the file itself is chmod 600.
SETTINGS_PATH = DATA_DIR / "settings.json"

_UPDATABLE_SETTINGS = {"anthropic_api_key", "openai_api_key", "elevenlabs_api_key",
                       "elevenlabs_voice_id", "sdk_agents"}


def _load_settings() -> dict:
    try:
        return _json.loads(SETTINGS_PATH.read_text())
    except Exception:  # noqa: BLE001 — absent/corrupt file = no overrides
        return {}


_settings = _load_settings()
ANTHROPIC_API_KEY = (_settings.get("anthropic_api_key") or "").strip() or ANTHROPIC_API_KEY
OPENAI_API_KEY = (_settings.get("openai_api_key") or "").strip() or OPENAI_API_KEY
ELEVENLABS_API_KEY = (_settings.get("elevenlabs_api_key") or "").strip() or ELEVENLABS_API_KEY
ELEVENLABS_VOICE_ID = (_settings.get("elevenlabs_voice_id") or "").strip() or ELEVENLABS_VOICE_ID
if isinstance(_settings.get("sdk_agents"), list):
    SDK_AGENTS = {str(a).strip() for a in _settings["sdk_agents"] if str(a).strip()}


def update_settings(changes: dict) -> None:
    """Apply + persist Settings-page changes. Callers must read the affected
    attributes at call time (config.X), never import them by value."""
    global ANTHROPIC_API_KEY, OPENAI_API_KEY, ELEVENLABS_API_KEY, \
        ELEVENLABS_VOICE_ID, SDK_AGENTS
    _settings.update({k: v for k, v in changes.items()
                      if k in _UPDATABLE_SETTINGS and v is not None})
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(_json.dumps(_settings, indent=2))
    os.chmod(SETTINGS_PATH, 0o600)
    if _settings.get("anthropic_api_key"):
        ANTHROPIC_API_KEY = _settings["anthropic_api_key"].strip()
    if _settings.get("openai_api_key"):
        OPENAI_API_KEY = _settings["openai_api_key"].strip()
    if _settings.get("elevenlabs_api_key"):
        ELEVENLABS_API_KEY = _settings["elevenlabs_api_key"].strip()
    if _settings.get("elevenlabs_voice_id"):
        ELEVENLABS_VOICE_ID = _settings["elevenlabs_voice_id"].strip()
    if isinstance(_settings.get("sdk_agents"), list):
        SDK_AGENTS = {str(a).strip() for a in _settings["sdk_agents"] if str(a).strip()}
