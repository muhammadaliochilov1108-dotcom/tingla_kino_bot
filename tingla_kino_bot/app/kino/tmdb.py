import asyncio

import aiohttp

from app.config import settings

API = "https://api.themoviedb.org/3"
session: aiohttp.ClientSession | None = None  # polling.py ichida ochiladi


def _auth() -> tuple[dict, dict]:
    """TMDB v3 API kaliti (query) yoki v4 o'qish tokeni (Bearer) ni qo'llab-quvvatlaydi."""
    key = settings.TMDB_API_KEY.strip()
    if key.startswith("eyJ"):  # v4 "API Read Access Token" (JWT)
        return {}, {"Authorization": f"Bearer {key}"}
    return {"api_key": key}, {}


async def tmdb(path, **params):
    if session is None:
        raise RuntimeError("TMDB sessiyasi ochilmagan")
    query, headers = _auth()
    params.update(query)
    async with session.get(f"{API}{path}", params=params, headers=headers) as r:
        r.raise_for_status()
        return await r.json()


async def youtube_ok(url):
    """Video o'chirilmagan va ochiq ekanini tekshiradi."""
    if session is None:
        return False
    try:
        async with session.get("https://www.youtube.com/oembed",
                               params={"url": url, "format": "json"},
                               timeout=aiohttp.ClientTimeout(total=6)) as r:
            return r.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False


async def find_trailer(videos, lang):
    items = [v for v in videos if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")]
    # Avval treyler, keyin foydalanuvchi tili, keyin rasmiy video
    items.sort(key=lambda v: (v["type"] != "Trailer", v.get("iso_639_1") != lang, not v.get("official")))
    urls = [f"https://www.youtube.com/watch?v={v['key']}" for v in items[:6] if v.get("key")]
    if not urls:
        return None
    # Barchasini parallel tekshiramiz, tartib bo'yicha birinchi ishlaydiganini qaytaramiz
    results = await asyncio.gather(*(youtube_ok(u) for u in urls))
    for url, ok in zip(urls, results):
        if ok:
            return url
    return None
