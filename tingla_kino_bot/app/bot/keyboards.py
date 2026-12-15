from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from app.bot.utils import fmt_duration
from app.db.models import Genre, Playlist, Track


def main_menu_kb(is_admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎬 Kino qidirish")],
        [
            KeyboardButton(text="🎶 Videodan topish"),
            KeyboardButton(text="🔍 Musiqa qidirish"),
        ],
        [
            KeyboardButton(text="📥 Havoladan yuklash"),
            KeyboardButton(text="🎙 Matn → Ovoz"),
        ],
        [
            KeyboardButton(text="🔥 Top-Chartlar"),
            KeyboardButton(text="🆕 Yangi treklar"),
        ],
        [
            KeyboardButton(text="🎼 Janrlar"),
            KeyboardButton(text="❤️ Sevimlilarim"),
        ],
        [
            KeyboardButton(text="📂 Pleylistlarim"),
            KeyboardButton(text="ℹ️ Yordam"),
        ],
    ]
    if is_admin:
        rows.append([KeyboardButton(text="🔐 Admin panel")])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="Bo'limni tanlang yoki video yuboring",
    )


# Asosiy menyudagi barcha tugma matnlari (holatni tozalash uchun ishlatiladi)
MENU_BUTTONS: frozenset[str] = frozenset(b.text for row in main_menu_kb(True).keyboard for b in row)


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="❌ Bekor qilish")]], resize_keyboard=True)


def skip_or_cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⏭ O'tkazib yuborish")],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def recognized_track_kb(token: str, shazam_url: str | None = None) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🎧 MP3 audio yuklash", callback_data=f"shz_aud:{token}"),
            InlineKeyboardButton(text="🎬 YouTube video", callback_data=f"shz_vid:{token}"),
        ]
    ]
    if shazam_url:
        rows.append([InlineKeyboardButton(text="🔗 Batafsil ko'rish", url=shazam_url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tts_voices_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇺🇿 Madina (O'zbek)", callback_data="tts_voice:uz-UZ-MadinaNeural"),
                InlineKeyboardButton(text="🇺🇿 Sardor (O'zbek)", callback_data="tts_voice:uz-UZ-SardorNeural"),
            ],
            [
                InlineKeyboardButton(text="🇷🇺 Svetlana (Rus)", callback_data="tts_voice:ru-RU-SvetlanaNeural"),
                InlineKeyboardButton(text="🇺🇸 Aria (Ingliz)", callback_data="tts_voice:en-US-AriaNeural"),
            ],
        ]
    )


def genres_inline_kb(genres: list[Genre], prefix: str = "genre") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🎵 {g.name}", callback_data=f"{prefix}:{g.id}")]
            for g in genres
        ]
    )


def tracks_inline_kb(
    tracks: list[Track],
    back_cb: str | None = None,
    extra_rows: list[list[InlineKeyboardButton]] | None = None,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"▶️ {t.artist} — {t.title} ({fmt_duration(t.duration_sec)})"[:64],
                callback_data=f"trk:{t.id}",
            )
        ]
        for t in tracks
    ]
    if extra_rows:
        rows.extend(extra_rows)
    if back_cb:
        rows.append([InlineKeyboardButton(text="⬅️ Orqaga", callback_data=back_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def external_tracks_kb(tokens: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """Global katalog natijalari uchun: raqamli tugma -> to'liq MP3 yuklash."""
    buttons = [InlineKeyboardButton(text=f"🎧 {idx}", callback_data=f"shz_aud:{token}") for idx, token in tokens]
    rows = [buttons[i : i + 5] for i in range(0, len(buttons), 5)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def playlist_view_kb(tracks: list[Track], playlist_id: int) -> InlineKeyboardMarkup:
    extra = [[InlineKeyboardButton(text="🗑 Pleylistni o'chirish", callback_data=f"pl_del:{playlist_id}")]]
    return tracks_inline_kb(tracks, back_cb="pl_list", extra_rows=extra)


def confirm_kb(yes_cb: str, no_cb: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Ha", callback_data=yes_cb),
                InlineKeyboardButton(text="❌ Yo'q", callback_data=no_cb),
            ]
        ]
    )


def track_actions_kb(track_id: int, is_fav: bool = False) -> InlineKeyboardMarkup:
    fav_text = "💔 Sevimlilardan olish" if is_fav else "❤️ Sevimlilarga qo'shish"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=fav_text, callback_data=f"fav_tgl:{track_id}"),
                InlineKeyboardButton(text="➕ Pleylistga", callback_data=f"pl_pick:{track_id}"),
            ]
        ]
    )


def playlists_inline_kb(playlists: list[Playlist], track_id_to_add: int | None = None) -> InlineKeyboardMarkup:
    rows = []
    for pl in playlists:
        if track_id_to_add is not None:
            cb = f"pl_add:{pl.id}:{track_id_to_add}"
            text = f"➕ {pl.title}"
        else:
            cb = f"pl_open:{pl.id}"
            text = f"📂 {pl.title}"[:64]
        rows.append([InlineKeyboardButton(text=text, callback_data=cb)])
    if track_id_to_add is None:
        rows.append([InlineKeyboardButton(text="✨ Yangi pleylist yaratish", callback_data="pl_new")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats")],
            [InlineKeyboardButton(text="➕ Yangi trek qo'shish", callback_data="adm:add_track")],
            [InlineKeyboardButton(text="🗑 Treklarni boshqarish", callback_data="adm:list_tracks")],
            [InlineKeyboardButton(text="📢 Ommaviy xabar", callback_data="adm:broadcast")],
        ]
    )


def admin_tracks_kb(tracks: list[Track]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"🗑 {t.artist} — {t.title}"[:64], callback_data=f"adm_del_trk:{t.id}")]
        for t in tracks
    ]
    rows.append([InlineKeyboardButton(text="⬅️ Admin menyuga qaytish", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_broadcast_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Barchaga yuborish", callback_data="adm_bc:send")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_bc:cancel")],
        ]
    )
