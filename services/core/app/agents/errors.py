"""Error taxonomy for agent runs.

Maps arbitrary exceptions onto three outcomes so callers can decide
programmatically what to do: retry (transient), stop and tell the user (fatal),
or pull the human in (needs_human). Typed isinstance checks against the
anthropic SDK come first — they are reliable; string patterns are only a
fallback for exceptions from tools and MCP servers we don't control.

Unknown errors default to FATAL, not retryable: agent runs are interactive and
tool errors are fed back to the model as text anyway, so blind retries of a
deterministic failure only burn tokens and the user's time.
"""
from __future__ import annotations

import anthropic


class AgentError(Exception):
    """Base class for classified agent errors."""

    retryable: bool = False
    needs_human: bool = False


class RetryableError(AgentError):
    """Transient failure — retrying with backoff can succeed."""

    retryable = True


class FatalError(AgentError):
    """Permanent failure — the same request would fail again."""


class EscalateError(AgentError):
    """Unfixable by the agent but fixable by the human right now (e.g. a
    rejected API key). Carries what to ask the user for."""

    needs_human = True

    def __init__(self, msg: str, kind: str = "", input_label: str = "",
                 secret: bool = False):
        super().__init__(msg)
        self.kind = kind
        self.input_label = input_label
        self.secret = secret


_RETRYABLE_PATTERNS = (
    "rate limit", "rate_limit", "too many requests", "429",
    "timeout", "timed out", "connection reset", "connection refused",
    "temporarily unavailable", "service unavailable", "overloaded",
    "502", "503", "529",
)

_FATAL_PATTERNS = (
    "permission denied", "access denied", "unauthorized", "forbidden",
    "401", "403",
)

_API_KEY_PATTERNS = ("invalid api key", "invalid_api_key", "invalid x-api-key")


def classify_error(exc: Exception) -> AgentError:
    """Classify an arbitrary exception into the taxonomy. Idempotent —
    already-classified errors pass through unchanged."""
    if isinstance(exc, AgentError):
        return exc

    if isinstance(exc, anthropic.AuthenticationError):
        return EscalateError(str(exc), kind="api_key",
                             input_label="Anthropic API key", secret=True)
    if isinstance(exc, anthropic.RateLimitError):
        return RetryableError(str(exc))
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return RetryableError(str(exc))
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500:
            return RetryableError(str(exc))
        return FatalError(str(exc))   # 4xx: bad request / not found / permission

    if isinstance(exc, PermissionError):
        return FatalError(str(exc))
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return RetryableError(str(exc))

    msg = str(exc).lower()
    if any(p in msg for p in _API_KEY_PATTERNS):
        return EscalateError(str(exc), kind="api_key",
                             input_label="Anthropic API key", secret=True)
    if any(p in msg for p in _FATAL_PATTERNS):
        return FatalError(str(exc))
    if any(p in msg for p in _RETRYABLE_PATTERNS):
        return RetryableError(str(exc))

    return FatalError(str(exc))


def suggest_action(error: Exception) -> str:
    """Short, speakable remediation hint for a classified error. This is what
    the UI shows (and the voice reads aloud) instead of a raw exception."""
    if isinstance(error, EscalateError) and error.kind == "api_key":
        return "The Anthropic API key was rejected — update ANTHROPIC_API_KEY in your .env."
    msg = str(error).lower()
    if any(p in msg for p in ("rate limit", "rate_limit", "429", "too many requests")):
        return "The API is rate-limited right now — wait a moment and try again."
    if any(p in msg for p in ("overloaded", "529", "503", "unavailable")):
        return "The API is overloaded right now — try again in a minute."
    if any(p in msg for p in ("connection", "timeout", "timed out", "unreachable")):
        return "I couldn't reach the Anthropic API — check your internet connection."
    if any(p in msg for p in ("401", "unauthorized", "api key", "authentication")):
        return "Check the Anthropic API key in your .env."
    if "not found" in msg or "404" in msg:
        return "A model or endpoint wasn't found — check the configured model names."
    if any(p in msg for p in ("permission", "forbidden", "access denied", "403")):
        return "Permission was denied — check what the agent is allowed to access."
    return "Something unexpected failed — check the run log for details."
