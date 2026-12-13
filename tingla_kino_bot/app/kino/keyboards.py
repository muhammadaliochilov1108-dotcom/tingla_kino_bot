from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.kino.texts import T


def lang_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O'zbek", callback_data="kino_lang:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="kino_lang:ru"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data="kino_lang:en"),
    ]])


def card_keyboard(buttons, others, lang):
    """Linklar, boshqa natijalar va tilni o'zgartirish tugmalari."""
    rows = list(buttons)
    for r in others:
        year = (r.get("release_date") or "")[:4]
        label = r.get("title") or "?"
        label = f"🔹 {label} ({year})" if year else f"🔹 {label}"
        rows.append([InlineKeyboardButton(text=label[:60], callback_data=f"kino_m:{r['id']}")])
    rows.append([InlineKeyboardButton(text=T[lang]["change_lang"], callback_data="kino_change")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
