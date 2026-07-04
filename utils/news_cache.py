import time
import logging
from typing import List

logger = logging.getLogger("lucy.news_cache")

_cache: dict[str, tuple[float, list[dict]]] = {}
CACHE_TTL = 1800  # 30 min

async def get_headlines(category: str = "top", limit: int = 5) -> List[str]:
    """Return cached headlines strings, fetching fresh if stale."""
    now = time.time()
    key = category
    if key in _cache:
        ts, items = _cache[key]
        if now - ts < CACHE_TTL:
            return [i["title"] for i in items[:limit]]
    # fetch fresh
    try:
        from cogs.news import _fetch_feed  # local import to avoid cycle
        items = await _fetch_feed(category, limit=limit)
        _cache[key] = (now, items)
        return [i["title"] for i in items]
    except Exception as e:
        logger.warning("news_cache fetch failed: %s", e)
        if key in _cache:
            return [i["title"] for i in _cache[key][1][:limit]]
        return []
