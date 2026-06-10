"""Voice layer (server-side only).

  - OpenAI Realtime: the browser does live STT over WebRTC, but it must NOT hold
    your real OpenAI key. The backend mints a SHORT-LIVED ephemeral token that the
    browser uses to open the Realtime connection.
  - ElevenLabs: text-to-speech is called ONLY here; audio is streamed back to the
    browser. The ElevenLabs key never reaches the client.

NOTE: the OpenAI Realtime session endpoint/shape has changed across versions. If
minting fails, check the current docs (platform.openai.com/docs/guides/realtime)
and adjust REALTIME_SESSION_URL / the request body below.
"""
# Keys are read from the config module at call time so Settings-page updates
# apply without a restart.
from . import config, http_client
from .config import OPENAI_REALTIME_MODEL, ELEVENLABS_MODEL

# GA Realtime flow (beta /sessions was retired 2026-05-12).
REALTIME_SESSION_URL = "https://api.openai.com/v1/realtime/client_secrets"
ELEVEN_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream"


class VoiceConfigError(Exception):
    pass


async def mint_realtime_token() -> dict:
    """Create an ephemeral OpenAI Realtime session token for the browser.

    Configured for transcription so the Realtime model acts as ears only — Claude
    remains the brain. Returns the raw session JSON (contains client_secret)."""
    if not config.OPENAI_API_KEY:
        raise VoiceConfigError("OPENAI_API_KEY is not set.")
    # GA shape: config nested under "session"; model is bound to the returned token.
    # We enable input-audio transcription (our ears) and turn detection.
    body = {
        "session": {
            "type": "realtime",
            "model": OPENAI_REALTIME_MODEL,
            "audio": {
                "input": {
                    "transcription": {"model": "gpt-4o-transcribe"},
                    # Semantic VAD: a model decides when you're DONE from your words, so you
                    # can pause mid-thought / speak 20s without being cut off. eagerness=low
                    # gives you the most speaking time. create_response=false keeps it
                    # transcription-only (Claude is the brain) — no wasted response tokens.
                    "turn_detection": {
                        "type": "semantic_vad",
                        "eagerness": "low",
                        "create_response": False,
                    },
                }
            },
        }
    }
    r = await http_client.client().post(
        REALTIME_SESSION_URL,
        headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}",
                 "Content-Type": "application/json"},
        json=body, timeout=20,
    )
    if r.status_code >= 400:
        raise VoiceConfigError(f"OpenAI session error {r.status_code}: {r.text[:300]}")
    return r.json()  # { "value": "ek_...", ... }


async def tts_bytes(text: str) -> bytes:
    """Return full MPEG audio from ElevenLabs. Raises VoiceConfigError with the
    real response body on failure (so the UI can show what went wrong)."""
    if not (config.ELEVENLABS_API_KEY and config.ELEVENLABS_VOICE_ID):
        raise VoiceConfigError("ELEVENLABS_API_KEY / ELEVENLABS_VOICE_ID not set.")
    url = ELEVEN_TTS_URL.format(voice=config.ELEVENLABS_VOICE_ID)
    payload = {
        "text": text[:5000],
        "model_id": ELEVENLABS_MODEL,
        "voice_settings": {"stability": 0.4, "similarity_boost": 0.8},
    }
    resp = await http_client.client().post(
        url,
        headers={"xi-api-key": config.ELEVENLABS_API_KEY, "accept": "audio/mpeg",
                 "Content-Type": "application/json"},
        json=payload, timeout=60,
    )
    if resp.status_code >= 400:
        raise VoiceConfigError(f"ElevenLabs {resp.status_code}: {resp.text[:400]}")
    return resp.content
