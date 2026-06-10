"""Model routing — one place to map an agent (and phase) to a concrete model.

Swap providers/models here without touching agent code. Phase-based routing
(e.g. cheap security scan vs. expensive final review) is your biggest cost lever.
"""
import os

# Concrete Anthropic model ids.
OPUS = "claude-opus-4-8"
SONNET = "claude-sonnet-4-6"
HAIKU = "claude-haiku-4-5-20251001"

# Testing phase: downgrade every Opus-tier agent (orchestrator, architect, security
# final review) to Sonnet to save cost. Set JARVIS_CHEAP_MODE=0 to restore Opus.
CHEAP_MODE = os.getenv("JARVIS_CHEAP_MODE", "1") not in ("0", "false", "False", "")

ROUTES: dict[str, object] = {
    "orchestrator": OPUS,
    "architect": OPUS,
    "coding": SONNET,
    "qa": SONNET,
    "pm": SONNET,
    "research": SONNET,
    "pr_writer": HAIKU,
    "memory": HAIKU,
    # phase-based example for later (MVP 4):
    "security": {"scan": HAIKU, "final_review": OPUS},
}


def resolve(agent: str, phase: str | None = None) -> str:
    route = ROUTES.get(agent, SONNET)
    if isinstance(route, dict):
        model = route.get(phase or "scan", HAIKU)
    else:
        model = route
    if CHEAP_MODE and model == OPUS:   # downgrade Opus -> Sonnet during testing
        return SONNET
    return model


# USD per 1,000,000 tokens (input, output).
# NOTE: list pricing as of June 2026 — re-verify when adding/upgrading models.
PRICING: dict[str, tuple[float, float]] = {
    OPUS: (5.0, 25.0),
    SONNET: (3.0, 15.0),
    HAIKU: (1.0, 5.0),
}


def cost_usd(model: str, token_in: int, token_out: int) -> float:
    pin, pout = PRICING.get(model, (3.0, 15.0))
    return token_in / 1e6 * pin + token_out / 1e6 * pout
