import html
from urllib.parse import quote_plus

from aiogram.types import InlineKeyboardButton

from app.config import settings
from app.kino.texts import DATA_LANG, T
from app.kino.tmdb import find_trailer, tmdb

POSTER_BASE = "https://image.tmdb.org/t/p/w500"


def movie_link(m, t, kind="movie"):
    """Kino linki: qonuniy ko'rish sahifasi -> TMDB sahifasi."""
    region = m.get("watch/providers", {}).get("results", {}).get(settings.REGION, {})
    providers = [p["provider_name"] for kind in ("flatrate", "free", "rent", "buy")
                 for p in region.get(kind, [])]
    if providers and region.get("link"):
        note = f"📍 {html.escape(', '.join(list(dict.fromkeys(providers))[:5]))} (JustWatch)"
        return InlineKeyboardButton(text=t["watch"], url=region["link"]), note

    url = f"https://www.themoviedb.org/{kind}/{m['id']}"
    return InlineKeyboardButton(text=t["page"], url=url), f"ℹ️ {t['no_watch']}"


def item_title(m):
    """Kinoda title, serialda name keladi."""
    return m.get("title") or m.get("name") or m.get("original_title") or m.get("original_name") or "?"


def item_date(m):
    return m.get("release_date") or m.get("first_air_date") or ""


async def movie_card(movie_id, lang, kind="movie"):
    t = T[lang]
    m = await tmdb(f"/{kind}/{movie_id}", language=DATA_LANG[lang],
                   append_to_response="credits,videos,watch/providers",
                   include_video_language=f"{lang},en,null")

    title, date = item_title(m), item_date(m)
    year = date[:4]
    is_tv = kind == "tv"
    people = m.get("created_by", []) if is_tv else [
        p for p in m.get("credits", {}).get("crew", []) if p.get("job") == "Director"]
    directors = ", ".join(p["name"] for p in people) or t["unknown"]
    genres = ", ".join(g["name"] for g in m.get("genres", [])[:4])
    votes = m.get("vote_count", 0)
    rating = f"{m.get('vote_average', 0):.1f}/10 ({votes} {t['votes']})" if votes else t["unknown"]

    text = (f"{'📺' if is_tv else '🎬'} <b>{html.escape(title)}</b> {f'({year})' if year else ''}\n\n"
            f"⭐ {t['rating']}: {rating}\n"
            f"📅 {t['date']}: {date or t['unknown']}\n"
            f"🎥 {t['creator' if is_tv else 'director']}: {html.escape(directors[:100])}")
    if genres:
        text += f"\n🎭 {t['genres']}: {html.escape(genres)}"
    if is_tv and m.get("number_of_seasons"):
        text += f"\n🗂 {t['seasons']}: {m['number_of_seasons']} ({m.get('number_of_episodes') or '?'} {t['episodes']})"
    elif m.get("runtime"):
        text += f"\n⏱ {t['runtime']}: {m['runtime']} {t['minutes']}"
    overview = m.get("overview")
    if overview:
        if len(overview) > 450:
            overview = overview[:450].rsplit(" ", 1)[0] + "…"
        text += f"\n\n{html.escape(overview)}"

    watch_button, note = movie_link(m, t, kind)
    text += f"\n\n{note}\n\n{t['again']}"

    trailer = await find_trailer(m.get("videos", {}).get("results", []), lang)
    if trailer:
        trailer_button = InlineKeyboardButton(text=t["trailer"], url=trailer)
    else:
        query = quote_plus(f"{m.get('original_title') or m.get('original_name') or title} {year} trailer")
        trailer_button = InlineKeyboardButton(
            text=t["search_tr"], url=f"https://www.youtube.com/results?search_query={query}")

    poster = f"{POSTER_BASE}{m['poster_path']}" if m.get("poster_path") else None
    return text, [[watch_button], [trailer_button]], poster
