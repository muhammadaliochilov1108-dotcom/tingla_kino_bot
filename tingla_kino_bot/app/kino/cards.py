import html
from urllib.parse import quote_plus

from aiogram.types import InlineKeyboardButton

from app.config import settings
from app.kino.texts import DATA_LANG, T
from app.kino.tmdb import find_trailer, tmdb

POSTER_BASE = "https://image.tmdb.org/t/p/w500"


def movie_link(m, t):
    """Kino linki: qonuniy ko'rish sahifasi -> TMDB sahifasi."""
    region = m.get("watch/providers", {}).get("results", {}).get(settings.REGION, {})
    providers = [p["provider_name"] for kind in ("flatrate", "free", "rent", "buy")
                 for p in region.get(kind, [])]
    if providers and region.get("link"):
        note = f"📍 {html.escape(', '.join(list(dict.fromkeys(providers))[:5]))} (JustWatch)"
        return InlineKeyboardButton(text=t["watch"], url=region["link"]), note

    url = f"https://www.themoviedb.org/movie/{m['id']}"
    return InlineKeyboardButton(text=t["page"], url=url), f"ℹ️ {t['no_watch']}"


async def movie_card(movie_id, lang):
    t = T[lang]
    m = await tmdb(f"/movie/{movie_id}", language=DATA_LANG[lang],
                   append_to_response="credits,videos,watch/providers",
                   include_video_language=f"{lang},en,null")

    title = m.get("title") or m.get("original_title") or "?"
    year = (m.get("release_date") or "")[:4]
    directors = ", ".join(p["name"] for p in m.get("credits", {}).get("crew", [])
                          if p.get("job") == "Director") or t["unknown"]
    votes = m.get("vote_count", 0)
    rating = f"{m.get('vote_average', 0):.1f}/10 ({votes} {t['votes']})" if votes else t["unknown"]

    text = (f"🎬 <b>{html.escape(title)}</b> {f'({year})' if year else ''}\n\n"
            f"⭐ {t['rating']}: {rating}\n"
            f"📅 {t['date']}: {m.get('release_date') or t['unknown']}\n"
            f"🎥 {t['director']}: {html.escape(directors[:100])}")
    overview = m.get("overview")
    if overview:
        if len(overview) > 450:
            overview = overview[:450].rsplit(" ", 1)[0] + "…"
        text += f"\n\n{html.escape(overview)}"

    watch_button, note = movie_link(m, t)
    text += f"\n\n{note}\n\n{t['again']}"

    trailer = await find_trailer(m.get("videos", {}).get("results", []), lang)
    if trailer:
        trailer_button = InlineKeyboardButton(text=t["trailer"], url=trailer)
    else:
        query = quote_plus(f"{m.get('original_title') or title} {year} trailer")
        trailer_button = InlineKeyboardButton(
            text=t["search_tr"], url=f"https://www.youtube.com/results?search_query={query}")

    poster = f"{POSTER_BASE}{m['poster_path']}" if m.get("poster_path") else None
    return text, [[watch_button], [trailer_button]], poster
