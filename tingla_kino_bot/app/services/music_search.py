import logging
import time
import httpx

logger = logging.getLogger(__name__)

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
CACHE_TTL_SECONDS = 600  # 10 daqiqa TTL kesh

_search_cache: dict[str, tuple[float, list[dict]]] = {}


async def search_external_music(query: str, limit: int = 8) -> list[dict]:
    """
    iTunes Search API orqali global musiqa va 30-soniyalik audio preview'larni qidiradi.
    Natijalar 10 daqiqa davomida keshlanadi; tarmoq xatosida bo'sh ro'yxat qaytaradi.
    """
    cleaned = query.strip().lower()
    if len(cleaned) < 2:
        return []

    now = time.monotonic()
    cached = _search_cache.get(cleaned)
    if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
        return cached[1]

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                ITUNES_SEARCH_URL,
                params={"term": cleaned, "media": "music", "entity": "song", "limit": limit},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        logger.warning("iTunes Search API xatosi: %s", exc)
        return cached[1] if cached else []

    results: list[dict] = []
    for item in data.get("results", []):
        preview = item.get("previewUrl")
        if not preview:
            continue
        results.append(
            {
                "external_id": item.get("trackId"),
                "title": item.get("trackName", "Noma'lum"),
                "artist": item.get("artistName", "Noma'lum"),
                "genre": item.get("primaryGenreName", "Pop"),
                "duration_sec": int((item.get("trackTimeMillis") or 30000) / 1000),
                "audio_url": preview,
                "cover_url": (item.get("artworkUrl100") or "").replace("100x100bb", "300x300bb"),
                "is_external": True,
            }
        )

    if len(_search_cache) > 500:  # keshni cheksiz o'sishdan saqlaymiz
        for key in [k for k, (ts, _) in _search_cache.items() if now - ts >= CACHE_TTL_SECONDS] or list(_search_cache)[:250]:
            _search_cache.pop(key, None)
    _search_cache[cleaned] = (now, results)
    return results
