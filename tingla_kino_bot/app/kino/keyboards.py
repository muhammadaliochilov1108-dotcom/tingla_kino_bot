from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.kino.cards import item_date, item_title
from app.kino.texts import T


def lang_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O'zbek", callback_data="kino_lang:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="kino_lang:ru"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data="kino_lang:en"),
    ]])


def trending_button(lang):
    return InlineKeyboardButton(text=T[lang]["trending"], callback_data="kino_trend")


def ask_keyboard(lang):
    return InlineKeyboardMarkup(inline_keyboard=[[trending_button(lang)]])


def result_rows(results):
    rows = []
    for r in results:
        kind = "tv" if r.get("media_type") == "tv" else "movie"
        year = item_date(r)[:4]
        label = f"{'📺' if kind == 'tv' else '🎬'} {item_title(r)[:45]}" + (f" ({year})" if year else "")
        rows.append([InlineKeyboardButton(text=label, callback_data=f"kino_m:{kind}:{r['id']}")])
    return rows


def card_keyboard(buttons, others, lang):
    """Linklar, boshqa natijalar, trend va tilni o'zgartirish tugmalari."""
    rows = list(buttons) + result_rows(others)
    rows.append([trending_button(lang)])
    rows.append([InlineKeyboardButton(text=T[lang]["change_lang"], callback_data="kino_change")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
