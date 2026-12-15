import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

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
from app.bot.states import AddGenreStates, AddTrackStates, BroadcastStates
from app.bot.utils import ensure_user, esc, safe_answer_callback, safe_edit_or_answer
from app.db.database import async_session
from app.db.models import Favorite, Genre, Playlist, Track, User
from app.services.media_downloader import validate_public_url

logger = logging.getLogger(__name__)
router = Router(name="admin_router")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

UPLOADS_DIR = Path(__file__).resolve().parents[2] / "media" / "uploads"
DEFAULT_COVER = ""
MAX_TG_DOWNLOAD_BYTES = 20 * 1024 * 1024
PAGE_SIZE = 20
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
        day_ago = datetime.now(timezone.utc) - timedelta(days=1)
        new_users = await session.scalar(select(func.count(User.id)).where(User.created_at >= day_ago)) or 0
        users_cnt = await session.scalar(select(func.count(User.id))) or 0
        tracks_cnt = await session.scalar(select(func.count(Track.id)).where(Track.is_active.is_(True))) or 0
        plays_sum = await session.scalar(select(func.coalesce(func.sum(Track.plays_count), 0))) or 0
        playlists_cnt = await session.scalar(select(func.count(Playlist.id))) or 0
        favs_cnt = await session.scalar(select(func.count(Favorite.id))) or 0

    text = (
        "📊 <b>Tingla Music statistikasi</b>\n\n"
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
    genre_id = int(callback.data.split(":")[1])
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


async def _ask_cover(message: Message, state: FSMContext) -> None:
    await state.set_state(AddTrackStates.cover)
    await message.answer(
        "🖼 Muqova rasmini yuboring yoki «⏭ O'tkazib yuborish» tugmasini bosing:",
        reply_markup=skip_or_cancel_kb(),
    )


@router.message(AddTrackStates.audio, F.audio)
async def process_track_audio_file(message: Message, state: FSMContext, bot: Bot) -> None:
    if message.audio.file_size and message.audio.file_size > MAX_TG_DOWNLOAD_BYTES:
        await message.answer("⚠️ Fayl 20 MB dan katta, Telegram uni botga bermaydi. Kichikroq fayl yuboring.")
        return
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(message.audio.file_name or "track.mp3").suffix or ".mp3"
    filename = f"{uuid.uuid4().hex}{ext}"
    await bot.download(message.audio, destination=UPLOADS_DIR / filename, timeout=180)

    await state.update_data(
        audio_url=f"media/uploads/{filename}",
        duration_sec=message.audio.duration or 0,
    )
    await _ask_cover(message, state)


@router.message(AddTrackStates.audio, F.text)
async def process_track_audio_url(message: Message, state: FSMContext) -> None:
    try:
        url = validate_public_url(message.text)
    except ValueError as exc:
        await message.answer(f"⚠️ {exc} Audio fayl yoki to'g'ri havola yuboring.")
        return
    if len(url) > 700:
        await message.answer("⚠️ Havola juda uzun (700 belgigacha).")
        return
    await state.update_data(audio_url=url, duration_sec=0)
    await _ask_cover(message, state)


@router.message(AddTrackStates.cover, F.photo)
async def process_track_cover_photo(message: Message, state: FSMContext, bot: Bot) -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.jpg"
    # Telegram audio muqovasi 320x320 dan oshmasligi kerak, shunga mos eng katta o'lchamni olamiz
    fitting = [ph for ph in message.photo if max(ph.width, ph.height) <= 320]
    await bot.download(fitting[-1] if fitting else message.photo[0], destination=UPLOADS_DIR / filename)
    await _save_new_track(message, state, cover_url=f"media/uploads/{filename}")


@router.message(AddTrackStates.cover, F.text == "⏭ O'tkazib yuborish")
async def process_track_cover_skip(message: Message, state: FSMContext) -> None:
    await _save_new_track(message, state, cover_url=DEFAULT_COVER)


# Kutilgandan boshqa turdagi xabar: jarayonni yo'qotmasdan eslatamiz
@router.message(AddTrackStates.genre)
@router.message(AddTrackStates.title)
@router.message(AddTrackStates.artist)
@router.message(AddTrackStates.audio)
@router.message(AddTrackStates.cover)
async def add_track_wrong_input(message: Message, state: FSMContext) -> None:
    hints = {
        AddTrackStates.genre.state: "Avval yuqoridagi ro'yxatdan janrni tanlang.",
        AddTrackStates.title.state: "Trek nomini matn ko'rinishida yuboring.",
        AddTrackStates.artist.state: "Ijrochi nomini matn ko'rinishida yuboring.",
        AddTrackStates.audio.state: "Audio fayl (musiqa sifatida) yoki https:// havola yuboring.",
        AddTrackStates.cover.state: "Rasm yuboring yoki «⏭ O'tkazib yuborish» tugmasini bosing.",
    }
    await message.answer(f"⚠️ {hints[await state.get_state()]} Bekor qilish: /cancel")


async def _save_new_track(message: Message, state: FSMContext, cover_url: str) -> None:
    data = await state.get_data()
    await state.clear()
    user = await ensure_user(message.from_user)

    async with async_session() as session:
        track = Track(
            genre_id=data["genre_id"],
            title=data["title"],
            artist=data["artist"],
            duration_sec=data.get("duration_sec", 0),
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


@router.callback_query(F.data == "adm:add_genre")
async def cb_add_genre_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddGenreStates.name)
    if callback.message:
        await callback.message.answer("🎼 Yangi janr nomini kiriting:", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(AddGenreStates.name, F.text)
async def process_genre_name(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if not 2 <= len(name) <= 60:
        await message.answer("Janr nomi 2 dan 60 tagacha belgi bo'lishi kerak.")
        return
    async with async_session() as session:
        session.add(Genre(name=name, slug=f"genre-{uuid.uuid4().hex[:12]}"))
        try:
            await session.commit()
        except IntegrityError:
            await message.answer("Bunday janr allaqachon bor. Boshqa nom kiriting:")
            return
    await state.clear()
    user = await ensure_user(message.from_user)
    await message.answer(
        f"✅ Yangi janr qo'shildi: <b>{esc(name)}</b>", parse_mode="HTML", reply_markup=main_menu_kb(user.is_admin)
    )


async def _show_tracks(callback: CallbackQuery, text: str, page: int = 0, restore_id: int | None = None) -> None:
    async with async_session() as session:
        tracks = (
            await session.scalars(
                select(Track)
                .where(Track.is_active.is_(True))
                .order_by(Track.id.desc())
                .offset(page * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
    await safe_edit_or_answer(
        callback,
        text,
        reply_markup=admin_tracks_kb(
            list(tracks[:PAGE_SIZE]), page=page, has_next=len(tracks) > PAGE_SIZE, restore_id=restore_id
        ),
    )


async def _set_track_active(track_id: int, is_active: bool) -> None:
    async with async_session() as session:
        await session.execute(update(Track).where(Track.id == track_id).values(is_active=is_active))
        await session.commit()


@router.callback_query(F.data.startswith("adm:list_tracks"))
async def cb_admin_list_tracks(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    await _show_tracks(callback, "🗑 O'chirish uchun trekni tanlang:", page=int(parts[2]) if len(parts) > 2 else 0)
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("adm_del_trk:"))
async def cb_admin_delete_track(callback: CallbackQuery) -> None:
    _, track_id, *rest = callback.data.split(":")
    await _set_track_active(int(track_id), False)
    await _show_tracks(
        callback,
        "✅ Trek o'chirildi. Qolgan faol treklar:",
        page=int(rest[0]) if rest else 0,
        restore_id=int(track_id),
    )
    await safe_answer_callback(callback, "Trek o'chirildi")


@router.callback_query(F.data.startswith("adm_rst_trk:"))
async def cb_admin_restore_track(callback: CallbackQuery) -> None:
    await _set_track_active(int(callback.data.split(":")[1]), True)
    await _show_tracks(callback, "↩️ Trek qaytarildi. Faol treklar:")
    await safe_answer_callback(callback, "Trek qaytarildi")


# --- OMMAVIY XABAR ---
@router.callback_query(F.data == "adm:broadcast")
async def cb_broadcast_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BroadcastStates.message)
    if callback.message:
        await callback.message.answer(
            "📢 Barcha foydalanuvchilarga yuboriladigan xabarni yuboring: matn, rasm, video yoki boshqa turdagi xabar.\n\n"
            "Matnni Telegram'ning o'zida bezashingiz yoki HTML teglar "
            "(&lt;b&gt;, &lt;i&gt;, &lt;a&gt;) bilan yozishingiz mumkin.",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
    await safe_answer_callback(callback)


def _is_manual_html(message: Message) -> bool:
    """Admin teglarni qo'lda yozganmi (Telegram'da bezalgan matn esa nusxa qilib yuboriladi)."""
    auto = {"url", "mention", "hashtag", "cashtag", "bot_command", "email", "phone_number"}
    return bool(message.text and "<" in message.text) and all(e.type in auto for e in message.entities or [])


async def _send_broadcast_item(bot: Bot, chat_id: int, data: dict) -> None:
    if data.get("html"):
        await bot.send_message(chat_id, data["html"], parse_mode="HTML")
    else:
        await bot.copy_message(chat_id, from_chat_id=data["from_chat_id"], message_id=data["message_id"])


@router.message(BroadcastStates.message)
async def process_broadcast_message(message: Message, state: FSMContext, bot: Bot) -> None:
    if _is_manual_html(message):
        data = {"html": message.text.strip()}
    else:
        data = {"from_chat_id": message.chat.id, "message_id": message.message_id}

    await message.answer("📢 Xabar ko'rinishi:")
    try:
        await _send_broadcast_item(bot, message.chat.id, data)
    except TelegramBadRequest as exc:
        logger.info("Ommaviy xabar namunasi yuborilmadi: %s", exc)
        await message.answer(
            "⚠️ Bu xabarni yuborib bo'lmaydi. HTML teglar to'g'ri yopilganini tekshirib, qayta yuboring:"
        )
        return

    await state.set_data(data)
    await state.set_state(BroadcastStates.confirm)
    await message.answer("Yuborishni tasdiqlaysizmi?", reply_markup=confirm_broadcast_kb())


@router.message(BroadcastStates.confirm)
async def broadcast_waiting_confirm(message: Message) -> None:
    await message.answer("Avval oldingi xabarni tasdiqlang yoki bekor qiling:", reply_markup=confirm_broadcast_kb())


async def _run_broadcast(bot: Bot, data: dict, admin_chat_id: int) -> None:
    async with async_session() as session:
        user_ids = (await session.scalars(select(User.telegram_id))).all()

    sent = blocked = failed = 0
    for uid in user_ids:
        for _ in range(3):
            try:
                await _send_broadcast_item(bot, uid, data)
                sent += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
                continue
            except TelegramForbiddenError:
                blocked += 1
            except TelegramAPIError as exc:
                logger.info("Ommaviy xabar yuborilmadi (%s): %s", uid, exc)
                failed += 1
            break
        else:
            failed += 1
        await asyncio.sleep(0.05)

    try:
        await bot.send_message(
            admin_chat_id,
            "📢 Ommaviy xabar yakunlandi.\n"
            f"✅ Yuborildi: {sent}\n🚫 Botni bloklagan: {blocked}\n❌ Xatolik: {failed}",
        )
    except TelegramAPIError as exc:
        logger.warning("Ommaviy xabar hisoboti yuborilmadi: %s", exc)


@router.callback_query(BroadcastStates.confirm, F.data == "adm_bc:send")
async def cb_broadcast_send(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    await state.clear()
    user = await ensure_user(callback.from_user)

    task = asyncio.create_task(_run_broadcast(bot, data, callback.from_user.id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    await safe_edit_or_answer(callback, "🚀 Ommaviy xabar yuborish fonda boshlandi.")
    if callback.message:
        await callback.message.answer("Asosiy menyu:", reply_markup=main_menu_kb(user.is_admin))
    await safe_answer_callback(callback)


@router.callback_query(BroadcastStates.confirm, F.data == "adm_bc:cancel")
async def cb_broadcast_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit_or_answer(callback, "❌ Ommaviy xabar bekor qilindi.", reply_markup=admin_panel_kb())
    await safe_answer_callback(callback)
