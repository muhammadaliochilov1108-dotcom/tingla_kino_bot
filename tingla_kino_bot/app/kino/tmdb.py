import asyncio

import aiohttp

from app.config import settings

API = "https://api.themoviedb.org/3"
session: aiohttp.ClientSession  # polling.py ichida ochiladi


class TmdbError(RuntimeError):
    """API kaliti URL ichida bo'lgani uchun asl xato matni logga chiqarilmaydi."""


async def tmdb(path, **params):
    params["api_key"] = settings.TMDB_API_KEY
    try:
        async with session.get(f"{API}{path}", params=params) as r:
            if r.status == 200:
                return await r.json()
            reason = f"HTTP {r.status}"
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        reason = type(exc).__name__
    raise TmdbError(f"TMDB {path}: {reason}")


async def youtube_ok(url):
    """Video o'chirilmagan va ochiq ekanini tekshiradi."""
    try:
        async with session.get("https://www.youtube.com/oembed",
                               params={"url": url, "format": "json"}) as r:
            return r.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False


async def find_trailer(videos, lang):
    items = [v for v in videos if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")]
    # Avval treyler, keyin foydalanuvchi tili, keyin rasmiy video
    items.sort(key=lambda v: (v["type"] != "Trailer", v.get("iso_639_1") != lang, not v.get("official")))
    for v in items[:8]:
        url = f"https://www.youtube.com/watch?v={v['key']}"
        if await youtube_ok(url):
            return url
    return None
