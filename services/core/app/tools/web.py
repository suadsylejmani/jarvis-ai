"""web_fetch — the ONLY sanctioned outbound network egress (Research agent).

Basic SSRF protection: only http/https, and private/loopback/link-local hosts
are blocked so the agent can't reach internal services or cloud metadata.
"""
import ipaddress
import re
import socket
import urllib.request
from urllib.parse import urlparse

MAX_BYTES = 200_000
TIMEOUT = 20
UA = "JarvisResearchAgent/0.1"


def _is_blocked_host(host: str) -> bool:
    if host in ("localhost", "0.0.0.0", "metadata.google.internal"):
        return True
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast):
                return True
    except (socket.gaierror, ValueError):
        return True  # unresolvable -> block
    return False


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


def web_fetch(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return f"BLOCKED: only http/https allowed (got '{parsed.scheme}')."
    if not parsed.hostname or _is_blocked_host(parsed.hostname):
        return f"BLOCKED: host '{parsed.hostname}' is private/internal or unresolvable."
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read(MAX_BYTES)
    except Exception as e:  # noqa: BLE001
        return f"ERROR fetching {url}: {e}"
    body = raw.decode("utf-8", errors="replace")
    if "html" in ctype:
        body = _strip_html(body)
    return f"[{ctype}] {url}\n\n{body[:MAX_BYTES]}"
