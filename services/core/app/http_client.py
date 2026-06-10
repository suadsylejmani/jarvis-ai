"""One shared httpx.AsyncClient for all outbound calls (voice, news, youtube).

Per-call `async with httpx.AsyncClient()` blocks open a fresh connection pool
each time — that burns file descriptors and loses keep-alive. Callers pass
their own per-request timeout/headers; the pool is closed once at app shutdown.
"""
import httpx

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(20),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
    return _client


async def aclose() -> None:
    if _client is not None and not _client.is_closed:
        await _client.aclose()
