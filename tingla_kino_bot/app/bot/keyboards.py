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
            KeyboardButton(text="💎 VIP obuna"),
        ],
        [KeyboardButton(text="ℹ️ Yordam")],
    ]
    if is_admin:
        rows[-1].append(KeyboardButton(text="🔐 Admin panel"))
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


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


def nav_row(page_cb: str, page: int, has_next: bool) -> list[list[InlineKeyboardButton]]:
    """Sahifalash tugmalari; bitta sahifa bo'lsa bo'sh ro'yxat."""
    row = []
    if page > 0:
        row.append(InlineKeyboardButton(text="◀️ Oldingi", callback_data=f"{page_cb}:{page - 1}"))
    if has_next:
        row.append(InlineKeyboardButton(text="Keyingi ▶️", callback_data=f"{page_cb}:{page + 1}"))
    return [row] if row else []


def tracks_inline_kb(
    tracks: list[Track],
    back_cb: str | None = None,
    page_cb: str = "",
    page: int = 0,
    has_next: bool = False,
    extra_rows: list[list[InlineKeyboardButton]] | None = None,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"▶️ {t.artist} — {t.title}" + (f" ({fmt_duration(t.duration_sec)})" if t.duration_sec else ""),
                callback_data=f"trk:{t.id}",
            )
        ]
        for t in tracks
    ]
    rows += nav_row(page_cb, page, has_next)
    rows += extra_rows or []
    if back_cb:
        rows.append([InlineKeyboardButton(text="⬅️ Orqaga", callback_data=back_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def search_results_kb(tokens: list[str], youtube_token: str) -> InlineKeyboardMarkup:
    """Raqamli tugmalar global natijalarni, oxirgisi so'rovning o'zini YouTube'dan yuklaydi."""
    rows = [
        [
            InlineKeyboardButton(text=f"⬇️ {i}", callback_data=f"shz_aud:{token}")
            for i, token in enumerate(tokens, 1)
        ]
    ] if tokens else []
    rows.append([InlineKeyboardButton(text="🎧 YouTube'dan MP3 topish", callback_data=f"shz_aud:{youtube_token}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
            text = f"📂 {pl.title}"
        rows.append([InlineKeyboardButton(text=text, callback_data=cb)])
    new_cb = "pl_new" if track_id_to_add is None else f"pl_new:{track_id_to_add}"
    rows.append([InlineKeyboardButton(text="✨ Yangi pleylist yaratish", callback_data=new_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def playlist_manage_rows(playlist_id: int, has_tracks: bool) -> list[list[InlineKeyboardButton]]:
    row = [InlineKeyboardButton(text="🗑 Pleylistni o'chirish", callback_data=f"pl_del:{playlist_id}")]
    if has_tracks:
        row.insert(0, InlineKeyboardButton(text="✏️ Tahrirlash", callback_data=f"pl_edit:{playlist_id}:0"))
    return [row]


def playlist_edit_kb(playlist_id: int, tracks: list[Track], page: int, has_next: bool) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"➖ {t.artist} — {t.title}", callback_data=f"pl_rm:{playlist_id}:{t.id}:{page}")]
        for t in tracks
    ]
    rows += nav_row(f"pl_edit:{playlist_id}", page, has_next)
    rows.append([InlineKeyboardButton(text="✅ Tayyor", callback_data=f"pl_open:{playlist_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def playlist_delete_kb(playlist_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🗑 Ha, o'chirilsin", callback_data=f"pl_delok:{playlist_id}"),
                InlineKeyboardButton(text="⬅️ Yo'q", callback_data=f"pl_open:{playlist_id}"),
            ]
        ]
    )


def vip_offer_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="💎 VIP haqida", callback_data="vip_open")]]
    )


def link_format_kb(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎧 MP3", callback_data=f"lnk_aud:{token}"),
                InlineKeyboardButton(text="🎬 Video", callback_data=f"lnk_vid:{token}"),
            ]
        ]
    )


def admin_panel_kb() -> InlineKeyboardMarkup:
    layout = [
        [("📊 Statistika", "adm:stats"), ("👥 Foydalanuvchilar", "adm:users:all:0")],
        [("💎 VIP lar", "adm:users:vip:0"), ("💰 To'lovlar", "adm:pays:0")],
        [("⚙️ VIP narxi va limitlar", "adm:config")],
        [("➕ Trek qo'shish", "adm:add_track"), ("🎼 Janr qo'shish", "adm:add_genre")],
        [("🗑 Treklarni boshqarish", "adm:list_tracks")],
        [("📢 Ommaviy xabar", "adm:broadcast")],
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=cb) for text, cb in row] for row in layout]
    )


def admin_tracks_kb(
    tracks: list[Track], page: int = 0, has_next: bool = False, restore_id: int | None = None
) -> InlineKeyboardMarkup:
    rows = []
    if restore_id is not None:
        rows.append([InlineKeyboardButton(text="↩️ O'chirilganni qaytarish", callback_data=f"adm_rst_trk:{restore_id}")])
    rows += [
        [InlineKeyboardButton(text=f"🗑 {t.artist} — {t.title}", callback_data=f"adm_del_trk:{t.id}:{page}")]
        for t in tracks
    ]
    rows += nav_row("adm:list_tracks", page, has_next)
    rows.append([InlineKeyboardButton(text="⬅️ Admin menyuga qaytish", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_broadcast_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Barchaga yuborish", callback_data="adm_bc:send")],
            [
                InlineKeyboardButton(text="💎 Faqat VIP", callback_data="adm_bc:vip"),
                InlineKeyboardButton(text="🆓 Faqat oddiylar", callback_data="adm_bc:free"),
            ],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_bc:cancel")],
        ]
    )
