"""Wake briefing — time-of-day greeting + a live AI snapshot from Hacker News
and GitHub trending. Both are public JSON APIs (no key, no scraping)."""
from datetime import datetime, date, timedelta
from urllib.parse import quote

from . import http_client

HN_URL = ("https://hn.algolia.com/api/v1/search"
          "?query=AI&tags=story&numericFilters=points>100&hitsPerPage=5")
GH_SEARCH = "https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page=5"
TIMEOUT = 12


async def _hacker_news() -> dict | None:
    try:
        r = await http_client.client().get(HN_URL, timeout=TIMEOUT)
        hits = r.json().get("hits", [])
        for h in hits:
            if h.get("title") and (h.get("url") or h.get("objectID")):
                return {
                    "source": "Hacker News",
                    "title": h["title"],
                    "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
                    "subtitle": f"{h.get('points', 0)} points",
                }
    except Exception:  # noqa: BLE001
        return None
    return None


async def _github_trending() -> dict | None:
    since = (date.today() - timedelta(days=21)).isoformat()
    queries = [f"AI created:>{since}", "topic:ai", "topic:llm"]
    headers = {"User-Agent": "JarvisBriefing", "Accept": "application/vnd.github+json"}
    try:
        for q in queries:
            r = await http_client.client().get(GH_SEARCH.format(q=quote(q)),
                                               headers=headers, timeout=TIMEOUT)
            items = r.json().get("items", []) if r.status_code == 200 else []
            if items:
                it = items[0]
                return {
                    "source": "GitHub",
                    "title": it["full_name"],
                    "url": it["html_url"],
                    "subtitle": f"★ {it.get('stargazers_count', 0):,} — "
                                f"{(it.get('description') or '').strip()[:120]}",
                }
    except Exception:  # noqa: BLE001
        return None
    return None


def _greeting() -> tuple[str, str]:
    now = datetime.now()
    h = now.hour
    part = "morning" if h < 12 else "afternoon" if h < 18 else "evening"
    clock = now.strftime("%I:%M %p").lstrip("0")
    return f"Good {part}, Sir. It's currently {clock}.", part


async def wake_briefing() -> dict:
    greeting, _ = _greeting()
    hn = await _hacker_news()
    gh = await _github_trending()

    items = [x for x in (gh, hn) if x]
    spoken = [greeting]
    if items:
        spoken.append("Here's what's notable in AI today.")
        if gh:
            spoken.append(f"On GitHub, {gh['title']} is gaining traction.")
        if hn:
            spoken.append(f"On Hacker News, {hn['title']}.")
    spoken.append("What are we building today?")

    return {
        "greeting": greeting,
        "items": items,
        "speech": " ".join(spoken),
    }
