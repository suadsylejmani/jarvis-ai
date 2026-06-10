"""Resolve a search query to a real YouTube video id (no API key).

The old `embed?listType=search` trick was disabled by YouTube ("video unavailable"),
so we fetch the results page and extract the first videoId, then embed it directly.
"""
import re
from urllib.parse import quote

from . import http_client

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
RESULTS = "https://www.youtube.com/results?search_query={q}"
_VID = re.compile(r'"videoId":"([0-9A-Za-z_-]{11})"')


async def resolve_video_id(query: str) -> str | None:
    try:
        r = await http_client.client().get(
            RESULTS.format(q=quote(query)), timeout=12,
            headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
        )
        m = _VID.search(r.text)
        return m.group(1) if m else None
    except Exception:  # noqa: BLE001
        return None
