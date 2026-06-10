"""MCP client — lets Jarvis's agents use external tool servers (Figma, browser, …).

Design notes:
- Fully OPTIONAL & graceful: if the `mcp` package isn't installed or a server isn't
  running, this degrades to "no MCP tools" and the rest of Jarvis is unaffected.
- Tools are namespaced "<server>__<tool>" so the loop knows which server to route to.
- Stateless per-call connections (open → initialize → call → close): simpler and robust
  than holding long-lived sessions inside FastAPI. Fine for localhost servers like Figma.
"""
import asyncio
from contextlib import asynccontextmanager

from .agents.errors import classify_error

_CALL_ATTEMPTS = 3

try:
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.stdio import stdio_client, StdioServerParameters
    try:
        from mcp.client.streamable_http import streamablehttp_client
    except Exception:  # older mcp without streamable-http
        streamablehttp_client = None
    _MCP_AVAILABLE = True
except Exception:  # noqa: BLE001 — mcp not installed yet
    _MCP_AVAILABLE = False


class MCPManager:
    def __init__(self) -> None:
        self.schemas_by_tool: dict[str, dict] = {}   # namespaced name -> Anthropic schema
        self.server_by_tool: dict[str, dict] = {}     # namespaced name -> server cfg
        self.available = _MCP_AVAILABLE

    @asynccontextmanager
    async def _open(self, cfg: dict):
        transport = cfg.get("transport", "sse")
        if transport == "stdio":
            params = StdioServerParameters(command=cfg["command"], args=cfg.get("args", []))
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    yield s
        elif transport == "streamable_http" and streamablehttp_client:
            async with streamablehttp_client(cfg["url"]) as (r, w, _):
                async with ClientSession(r, w) as s:
                    yield s
        else:  # sse (Figma desktop Dev Mode default)
            async with sse_client(cfg["url"]) as (r, w):
                async with ClientSession(r, w) as s:
                    yield s

    async def discover_all(self, servers: list[dict]) -> None:
        if not _MCP_AVAILABLE:
            return
        for cfg in servers:
            try:
                async with self._open(cfg) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    for t in tools:
                        ns = f"{cfg['name']}__{t.name}"
                        self.schemas_by_tool[ns] = {
                            "name": ns,
                            "description": (t.description or t.name)[:1000],
                            "input_schema": t.inputSchema or {"type": "object", "properties": {}},
                        }
                        self.server_by_tool[ns] = cfg
                print(f"[mcp] connected '{cfg['name']}' — {len(tools)} tools")
            except Exception as e:  # noqa: BLE001 — non-fatal: server may be off
                print(f"[mcp] could not connect '{cfg.get('name')}' : {e}")

    def is_mcp(self, name: str) -> bool:
        return name in self.server_by_tool

    def schemas_for(self, server: str) -> list[dict]:
        return [s for n, s in self.schemas_by_tool.items()
                if self.server_by_tool[n]["name"] == server]

    async def call(self, name: str, args: dict) -> str:
        cfg = self.server_by_tool.get(name)
        if not cfg:
            return f"ERROR: unknown MCP tool {name}"
        orig = name.split("__", 1)[1]
        res = None
        for attempt in range(_CALL_ATTEMPTS):
            try:
                async with self._open(cfg) as session:
                    await session.initialize()
                    res = await session.call_tool(orig, arguments=args or {})
                break
            except Exception as e:  # noqa: BLE001
                # Sessions are per-call, so a server mid-restart or a dropped
                # socket is common — retry transient failures before giving up.
                err = classify_error(e)
                if not err.retryable or attempt == _CALL_ATTEMPTS - 1:
                    return f"ERROR calling {name}: {err}"
                await asyncio.sleep(1.5 * (attempt + 1))
        parts: list[str] = []
        for c in getattr(res, "content", []) or []:
            kind = getattr(c, "type", None)
            if kind == "text":
                parts.append(c.text)
            elif kind == "image":
                parts.append("[image returned by tool]")
            else:
                parts.append(str(c)[:500])
        return "\n".join(parts) or "(no output)"


manager = MCPManager()
