"""Botdagi linklarni haqiqiy ma'lumot bilan tekshiradi: python check_links.py"""
import asyncio

import aiohttp

from app.kino import tmdb
from app.kino.cards import movie_card

MOVIES = ["Avatar", "Titanic", "Joker", "Inception", "Interstellar", "Gladiator", "Shrek",
          "The Matrix", "Forrest Gump", "Parasite", "Брат", "3 Idiots", "Coco", "Dune",
          "Oppenheimer", "The Godfather", "Home Alone", "Troy", "Up", "Braveheart"]


async def status(url):
    if "youtube.com/watch" in url:
        return 200 if await tmdb.youtube_ok(url) else 404
    try:
        async with tmdb.session.get(url, headers={"User-Agent": "Mozilla/5.0"}) as r:
            return r.status
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return 0


async def main():
    good = bad = unsure = searches = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
        tmdb.session = s
        for name in MOVIES:
            try:
                found = (await tmdb.tmdb("/search/movie", query=name))["results"]
                _, buttons, _ = await movie_card(found[0]["id"], "uz")
            except Exception as e:
                print(f"XATO     {name}: {type(e).__name__}")
                bad += 1
                continue
            for row in buttons:
                url = row[0].url
                searches += "search_query=" in url
                code = await status(url)
                if code == 200:
                    good += 1
                elif code in (403, 429):
                    unsure += 1
                    print(f"QO'LDA   {name}: {url}")
                else:
                    bad += 1
                    print(f"ISHLAMADI {name} ({code}): {url}")

    total = good + bad
    print(f"\nIshladi: {good}/{total} ({good / total:.0%})" if total else "Tekshirib bo'lmadi")
    print(f"Qo'lda tekshirish kerak: {unsure}")
    print(f"Aniq treyler o'rniga qidiruv linki: {searches}")


if __name__ == "__main__":
    asyncio.run(main())
