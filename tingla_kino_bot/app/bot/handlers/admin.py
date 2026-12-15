import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select, update

from app.bot.filters import IsAdminFilter
from app.bot.keyboards import (
    admin_panel_kb,
    admin_tracks_kb,
    cancel_kb,
    confirm_broadcast_kb,
    genres_inline_kb,
    main_menu_kb,
    skip_or_cancel_kb,
)
from app.bot.states import AddTrackStates, BroadcastStates
from app.bot.utils import cb_ints, ensure_user, esc, safe_answer_callback, safe_edit_or_answer
from app.config import settings
from app.db.database import async_session
from app.db.models import Favorite, Genre, Playlist, Track, User

logger = logging.getLogger(__name__)
router = Router(name="admin_router")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

UPLOADS_DIR = Path(__file__).resolve().parents[2] / "media" / "uploads"
DEFAULT_COVER = ""
_background_tasks: set[asyncio.Task] = set()


@router.message(Command("admin"))
@router.message(F.text == "🔐 Admin panel")
async def admin_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    await message.answer("🔐 <b>Admin boshqaruv paneli</b>", parse_mode="HTML", reply_markup=admin_panel_kb())


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit_or_answer(callback, "🔐 <b>Admin boshqaruv paneli</b>", reply_markup=admin_panel_kb())
    await safe_answer_callback(callback)


@router.callback_query(F.data == "adm:stats")
async def cb_admin_stats(callback: CallbackQuery) -> None:
    async with async_session() as session:
        users_cnt = await session.scalar(select(func.count(User.id))) or 0
        tracks_cnt = await session.scalar(select(func.count(Track.id)).where(Track.is_active.is_(True))) or 0
        plays_sum = await session.scalar(select(func.coalesce(func.sum(Track.plays_count), 0))) or 0
        playlists_cnt = await session.scalar(select(func.count(Playlist.id))) or 0
        favs_cnt = await session.scalar(select(func.count(Favorite.id))) or 0
        since = datetime.now(timezone.utc) - timedelta(days=1)
        new_users = await session.scalar(select(func.count(User.id)).where(User.created_at >= since)) or 0

    text = (
        f"📊 <b>{esc(settings.APP_NAME)} statistikasi</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{users_cnt}</b> (24 soatda +{new_users})\n"
        f"🎵 Faol treklar: <b>{tracks_cnt}</b>\n"
        f"▶️ Jami tinglashlar: <b>{plays_sum}</b>\n"
        f"📂 Pleylistlar: <b>{playlists_cnt}</b>\n"
        f"❤️ Sevimlilar: <b>{favs_cnt}</b>"
    )
    await safe_edit_or_answer(callback, text, reply_markup=admin_panel_kb())
    await safe_answer_callback(callback)


@router.callback_query(F.data == "adm:add_track")
async def cb_add_track_start(callback: CallbackQuery, state: FSMContext) -> None:
    async with async_session() as session:
        genres = (await session.scalars(select(Genre).where(Genre.is_active.is_(True)).order_by(Genre.id))).all()
    if not genres:
        await safe_answer_callback(callback, "Janrlar mavjud emas.", show_alert=True)
        return

    await state.set_state(AddTrackStates.genre)
    await safe_edit_or_answer(
        callback,
        "➕ <b>Yangi trek qo'shish</b>\n\nAvval janrni tanlang:",
        reply_markup=genres_inline_kb(list(genres), prefix="adm_genre"),
    )
    await safe_answer_callback(callback)


@router.callback_query(AddTrackStates.genre, F.data.startswith("adm_genre:"))
async def cb_add_track_genre(callback: CallbackQuery, state: FSMContext) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    genre_id = ids[0]
    await state.update_data(genre_id=genre_id)
    await state.set_state(AddTrackStates.title)
    if callback.message:
        await callback.message.answer("🎵 Trek nomini kiriting:", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(AddTrackStates.title, F.text)
async def process_track_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if len(title) < 2 or len(title) > 140:
        await message.answer("Trek nomi 2 dan 140 tagacha belgi bo'lishi kerak.")
        return
    await state.update_data(title=title)
    await state.set_state(AddTrackStates.artist)
    await message.answer("👤 Ijrochi nomini kiriting:", reply_markup=cancel_kb())


@router.message(AddTrackStates.artist, F.text)
async def process_track_artist(message: Message, state: FSMContext) -> None:
    artist = (message.text or "").strip()
    if len(artist) < 2 or len(artist) > 140:
        await message.answer("Ijrochi nomi 2 dan 140 tagacha belgi bo'lishi kerak.")
        return
    await state.update_data(artist=artist)
    await state.set_state(AddTrackStates.audio)
    await message.answer(
        "🎧 Audio fayl yuboring (MP3/WAV/M4A) yoki to'g'ridan-to'g'ri audio havola (https://...) kiriting:",
        reply_markup=cancel_kb(),
    )


MAX_TG_DOWNLOAD_BYTES = 20 * 1024 * 1024


def _audio_document(message: Message) -> bool:
    return bool(message.document and (message.document.mime_type or "").startswith("audio/"))


@router.message(AddTrackStates.audio, F.audio)
@router.message(AddTrackStates.audio, _audio_document)
async def process_track_audio_file(message: Message, state: FSMContext, bot: Bot) -> None:
    media = message.audio or message.document
    if media.file_size and media.file_size > MAX_TG_DOWNLOAD_BYTES:
        await message.answer("⚠️ Fayl 20 MB dan katta (Telegram cheklovi). Kichikroq fayl yoki havola yuboring.")
        return
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(media.file_name or "track.mp3").suffix or ".mp3"
    filename = f"{uuid.uuid4().hex}{ext}"
    dest = UPLOADS_DIR / filename
    await bot.download(media, destination=dest)

    await state.update_data(
        audio_url=f"media/uploads/{filename}",
        duration_sec=getattr(media, "duration", None) or 180,
    )
    await state.set_state(AddTrackStates.cover)
    await message.answer(
        "🖼 Muqova rasmini yuboring yoki «⏭ O'tkazib yuborish» tugmasini bosing:",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(AddTrackStates.audio, F.text)
async def process_track_audio_url(message: Message, state: FSMContext) -> None:
    url = (message.text or "").strip()
    if not url.startswith(("http://", "https://")):
        await message.answer("Iltimos, haqiqiy audio fayl yoki http(s):// havola yuboring.")
        return
    await state.update_data(audio_url=url, duration_sec=180)
    await state.set_state(AddTrackStates.cover)
    await message.answer(
        "🖼 Muqova rasmini yuboring yoki «⏭ O'tkazib yuborish» tugmasini bosing:",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(AddTrackStates.cover, F.photo)
async def process_track_cover_photo(message: Message, state: FSMContext, bot: Bot) -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.jpg"
    dest = UPLOADS_DIR / filename
    await bot.download(message.photo[-1], destination=dest)
    await _save_new_track(message, state, cover_url=f"media/uploads/{filename}")


@router.message(AddTrackStates.cover, F.text == "⏭ O'tkazib yuborish")
@router.message(AddTrackStates.cover, Command("skip"))
async def process_track_cover_skip(message: Message, state: FSMContext) -> None:
    await _save_new_track(message, state, cover_url=DEFAULT_COVER)


async def _save_new_track(message: Message, state: FSMContext, cover_url: str) -> None:
    data = await state.get_data()
    await state.clear()
    user = await ensure_user(message.from_user)

    async with async_session() as session:
        track = Track(
            genre_id=data["genre_id"],
            title=data["title"],
            artist=data["artist"],
            duration_sec=data.get("duration_sec", 180),
            audio_url=data["audio_url"],
            cover_url=cover_url,
            is_active=True,
        )
        session.add(track)
        await session.commit()

    await message.answer(
        f"✅ Yangi trek qo'shildi: <b>{esc(data['artist'])} — {esc(data['title'])}</b>",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )


@router.callback_query(F.data == "adm:list_tracks")
async def cb_admin_list_tracks(callback: CallbackQuery) -> None:
    async with async_session() as session:
        tracks = (
            await session.scalars(select(Track).where(Track.is_active.is_(True)).order_by(Track.id.desc()).limit(25))
        ).all()
    await safe_edit_or_answer(
        callback,
        "🗑 O'chirish uchun trekni tanlang:",
        reply_markup=admin_tracks_kb(list(tracks)),
    )
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("adm_del_trk:"))
async def cb_admin_delete_track(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    track_id = ids[0]
    async with async_session() as session:
        await session.execute(update(Track).where(Track.id == track_id).values(is_active=False))
        await session.commit()
        tracks = (
            await session.scalars(select(Track).where(Track.is_active.is_(True)).order_by(Track.id.desc()).limit(25))
        ).all()

    await safe_edit_or_answer(
        callback,
        "✅ Trek o'chirildi. Qolgan faol treklar:",
        reply_markup=admin_tracks_kb(list(tracks)),
    )
    await safe_answer_callback(callback, "Trek o'chirildi")


@router.callback_query(F.data == "adm:broadcast")
async def cb_broadcast_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BroadcastStates.message)
    if callback.message:
        await callback.message.answer(
            "📢 Barcha foydalanuvchilarga yuboriladigan xabarni yuboring.\n"
            "Matn (HTML: &lt;b&gt;, &lt;i&gt;, &lt;a&gt;), rasm, video, audio yoki hujjat bo'lishi mumkin:",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
    await safe_answer_callback(callback)


@router.message(BroadcastStates.message, F.text)
async def process_broadcast_text(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Xabar matni bo'sh bo'lmasligi kerak.")
        return

    try:
        await message.answer(
            f"📢 <b>Xabar ko'rinishi:</b>\n\n{text}\n\nYuborishni tasdiqlaysizmi?",
            parse_mode="HTML",
            reply_markup=confirm_broadcast_kb(),
        )
    except TelegramBadRequest:
        await message.answer(
            "⚠️ HTML teglarida xatolik bor (masalan, yopilmagan teg). Iltimos, matnni tuzatib qayta yuboring:"
        )
        return

    await state.update_data(text=text, copy_from=None)
    await state.set_state(BroadcastStates.confirm)


@router.message(BroadcastStates.message, F.photo | F.video | F.audio | F.document | F.animation | F.voice)
async def process_broadcast_media(message: Message, state: FSMContext) -> None:
    await message.answer(
        "📢 Yuqoridagi xabar barcha foydalanuvchilarga nusxa sifatida yuboriladi. Tasdiqlaysizmi?",
        reply_to_message_id=message.message_id,
        reply_markup=confirm_broadcast_kb(),
    )
    await state.update_data(text=None, copy_from=[message.chat.id, message.message_id])
    await state.set_state(BroadcastStates.confirm)


async def _send_one(bot: Bot, uid: int, text: str | None, copy_from: list[int] | None) -> None:
    if copy_from:
        await bot.copy_message(uid, from_chat_id=copy_from[0], message_id=copy_from[1])
    else:
        await bot.send_message(uid, text, parse_mode="HTML")


async def _run_broadcast(bot: Bot, text: str | None, copy_from: list[int] | None, admin_chat_id: int) -> None:
    async with async_session() as session:
        user_ids = (await session.scalars(select(User.telegram_id))).all()

    sent = 0
    failed = 0
    for uid in user_ids:
        for _attempt in range(3):
            try:
                await _send_one(bot, uid, text, copy_from)
                sent += 1
                break
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
            except TelegramAPIError:  # bot bloklangan, chat topilmadi va h.k.
                failed += 1
                break
        else:
            failed += 1
        await asyncio.sleep(0.05)  # ~20 xabar/soniya — Telegram limitidan past

    try:
        await bot.send_message(
            admin_chat_id,
            f"📢 Ommaviy xabar yakunlandi.\n✅ Yuborildi: {sent}\n❌ Yetkazilmadi: {failed}",
        )
    except TelegramAPIError:
        pass


@router.callback_query(BroadcastStates.confirm, F.data == "adm_bc:send")
async def cb_broadcast_send(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    await state.clear()
    user = await ensure_user(callback.from_user)
    text, copy_from = data.get("text"), data.get("copy_from")
    if not text and not copy_from:
        await safe_answer_callback(callback, "Xabar topilmadi, qaytadan boshlang.", show_alert=True)
        return

    task = asyncio.create_task(_run_broadcast(bot, text, copy_from, callback.from_user.id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    await safe_edit_or_answer(callback, "🚀 Ommaviy xabar yuborish fonda boshlandi.")
    if callback.message:
        await callback.message.answer("Asosiy menyu:", reply_markup=main_menu_kb(user.is_admin))
    await safe_answer_callback(callback)


@router.callback_query(BroadcastStates.confirm, F.data == "adm_bc:cancel")
async def cb_broadcast_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(callback.from_user)
    await safe_edit_or_answer(callback, "❌ Ommaviy xabar bekor qilindi.", reply_markup=admin_panel_kb())
    if callback.message:
        await callback.message.answer("Asosiy menyu:", reply_markup=main_menu_kb(user.is_admin))
    await safe_answer_callback(callback)
