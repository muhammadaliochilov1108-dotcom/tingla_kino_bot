import logging
import tempfile
import uuid
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.bot.keyboards import (
    cancel_kb,
    genres_inline_kb,
    link_format_kb,
    main_menu_kb,
    recognized_track_kb,
    search_results_kb,
    track_actions_kb,
    tracks_inline_kb,
    tts_voices_kb,
    vip_offer_kb,
)
from app.bot.states import DownloadStates, SearchStates, TtsStates
from app.bot.utils import (
    BUSY_TEXT,
    UPLOAD_TIMEOUT,
    ensure_user,
    esc,
    extract_url,
    fmt_duration,
    safe_answer_callback,
    safe_delete,
    safe_edit_or_answer,
    safe_edit_text,
    user_job,
)
from app.config import settings
from app.db.database import async_session, norm_text
from app.db.models import Favorite, Genre, Track, User
from app.services import vip
from app.services.media_downloader import DownloadError, download_from_url, search_and_download_youtube
from app.services.music_search import search_external_music
from app.services.shazam_service import (
    RecognizedTrack,
    get_recognized_track,
    recognize_song_from_media,
    store_recognized_track,
)
from app.services.tts_service import SUPPORTED_VOICES, synthesize_speech

logger = logging.getLogger(__name__)
router = Router(name="user_router")

MEDIA_DIR = Path(__file__).resolve().parents[2] / "media"
MAX_TG_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API getFile 20 MB chegarasi
MAX_QUERY_CHARS = 150
PAGE_SIZE = 10
MAX_CACHED_FILES = 2000

# Telegram'ga bir marta yuklangan fayllar: qayta so'ralganda file_id orqali darhol yuboriladi
_file_ids: dict[str, str] = {}
# VIP uchun MP3/video tanlash tugmalari ortidagi havolalar
_links: dict[str, str] = {}


def _job(user: User):
    return user_job(user.telegram_id, vip.VIP_PARALLEL_JOBS if vip.is_vip(user) else 1)


async def _limit_reached(message: Message, user: User) -> bool:
    if await vip.downloads_left(user) != 0:
        return False
    await message.answer(
        "🌙 Bugungi bepul yuklashlaringiz tugadi. Ertaga yana yuklashingiz mumkin, "
        "yoki 💎 VIP bilan hoziroq cheksiz davom eting.",
        reply_markup=vip_offer_kb(),
    )
    return True


def _tts_limit(user: User) -> int:
    return vip.VIP_TTS_CHARS if vip.is_vip(user) else vip.FREE_TTS_CHARS


def _remember_file(key: str, file_id: str) -> None:
    if len(_file_ids) >= MAX_CACHED_FILES:
        _file_ids.pop(next(iter(_file_ids)))
    _file_ids[key] = file_id


async def _send_cached(message: Message, key: str, kind: str, **kwargs) -> bool:
    file_id = _file_ids.get(key)
    if not file_id:
        return False
    try:
        if kind == "video":
            await message.answer_video(video=file_id, parse_mode="HTML", **kwargs)
        else:
            await message.answer_audio(audio=file_id, parse_mode="HTML", **kwargs)
        return True
    except TelegramBadRequest:
        _file_ids.pop(key, None)
        return False


async def _send_track_audio(message: Message, track: Track, user_id: int) -> None:
    async with async_session() as session:
        is_fav = bool(
            await session.scalar(
                select(Favorite.id).where(Favorite.user_id == user_id, Favorite.track_id == track.id)
            )
        )

    caption = f"🎵 <b>{esc(track.title)}</b>\n👤 {esc(track.artist)}"
    if track.duration_sec:
        caption += f" • ⏱ {fmt_duration(track.duration_sec)}"
    kb = track_actions_kb(track.id, is_fav=is_fav)
    key = f"track:{track.id}"

    if not await _send_cached(message, key, "audio", caption=caption, reply_markup=kb):
        thumbnail = None
        if track.audio_url.startswith("media/"):
            local_file = MEDIA_DIR / track.audio_url.removeprefix("media/")
            audio = FSInputFile(local_file, filename=f"{track.artist} - {track.title}{local_file.suffix}")
            cover = MEDIA_DIR / track.cover_url.removeprefix("media/")
            if track.cover_url.startswith("media/") and cover.is_file():
                thumbnail = FSInputFile(cover)
        else:
            audio = track.audio_url
        try:
            sent = await message.bot(
                message.answer_audio(
                    audio=audio,
                    title=track.title,
                    performer=track.artist,
                    duration=track.duration_sec or None,
                    thumbnail=thumbnail,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=kb,
                ),
                request_timeout=UPLOAD_TIMEOUT,
            )
        except (TelegramAPIError, OSError) as exc:
            logger.warning("Audio yuborishda xatolik (track_id=%s): %s", track.id, exc)
            await message.answer(f"{caption}\n\n⚠️ Bu trek audiosi vaqtincha mavjud emas.", parse_mode="HTML")
            return
        if sent.audio:
            _remember_file(key, sent.audio.file_id)

    async with async_session() as session:
        await session.execute(
            update(Track).where(Track.id == track.id).values(plays_count=Track.plays_count + 1)
        )
        await session.commit()


# --- VIDEODAN TOPISH ---
@router.message(F.text == "🎶 Videodan topish")
async def prompt_shazam(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    await message.answer(
        "🎶 <b>Video yoki audiodan qo'shiqni topish</b>\n\n"
        "Menga qo'shiq yangrayotgan <b>video</b>, <b>dumaloq video</b>, <b>ovozli xabar</b> yoki <b>audio</b> yuboring.\n"
        "Men qo'shiq nomini aniqlab, uning <b>MP3 audiosi</b> yoki <b>YouTube videosini</b> yuklab beraman!",
        parse_mode="HTML",
    )


@router.message(
    F.chat.type == "private",
    F.video | F.video_note | F.voice | F.audio | F.document.mime_type.regexp(r"^(audio|video)/"),
    ~F.animation,
)
async def recognize_media_message(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)

    media = message.video or message.video_note or message.voice or message.audio or message.document
    if media.file_size and media.file_size > MAX_TG_DOWNLOAD_BYTES:
        await message.answer(
            "⚠️ Fayl hajmi 20 MB dan katta. Telegram cheklovi sababli 20 MB gacha bo'lgan video/audio yuboring "
            "yoki uning qisqa qismini kesib tashlang."
        )
        return

    with _job(user) as free:
        if not free:
            await message.answer(BUSY_TEXT)
            return
        status_msg = await message.answer("🎧 Video/audiodagi musiqa tahlil qilinmoqda...")
        try:
            with tempfile.TemporaryDirectory(prefix="tingla_in_") as tmp_dir:
                media_path = Path(tmp_dir) / "input"  # ffmpeg formatni kengaytmasiz ham aniqlaydi
                await bot.download(media, destination=media_path, timeout=180)
                recognized = await recognize_song_from_media(media_path)
        except Exception:
            logger.warning("Qo'shiqni aniqlashda xatolik", exc_info=True)
            await safe_edit_text(
                status_msg, "❌ Aniqlab bo'lmadi. Faylda ovoz borligini tekshirib, birozdan keyin qayta yuboring."
            )
            return

    if not recognized:
        await safe_edit_text(
            status_msg,
            "😔 Afsus, bu video/audiodan qo'shiqni aniqlab bo'lmadi. "
            "Musiqa aniqroq eshitiladigan qismini yuborib ko'ring.",
        )
        return

    token = store_recognized_track(recognized)
    album_line = f"\n💿 Albom: {esc(recognized.album)}" if recognized.album else ""
    caption = (
        f"🎵 <b>Qo'shiq topildi!</b>\n\n"
        f"🎤 <b>{esc(recognized.artist)}</b> — <b>{esc(recognized.title)}</b>"
        f"{album_line}\n\n"
        "Quyidagi tugmalar orqali MP3 audio yoki YouTube videosini yuklab oling:"
    )
    kb = recognized_track_kb(token, shazam_url=recognized.shazam_url)

    await safe_delete(status_msg)
    if recognized.cover_url:
        try:
            await message.answer_photo(photo=recognized.cover_url, caption=caption, parse_mode="HTML", reply_markup=kb)
            return
        except TelegramAPIError as exc:
            logger.info("Muqova yuborilmadi: %s", exc)
    await message.answer(caption, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("shz_aud:"))
async def cb_shazam_download_audio(callback: CallbackQuery) -> None:
    await _send_from_youtube(callback, "audio")


@router.callback_query(F.data.startswith("shz_vid:"))
async def cb_shazam_download_video(callback: CallbackQuery) -> None:
    await _send_from_youtube(callback, "video")


async def _send_from_youtube(callback: CallbackQuery, kind: str) -> None:
    """Aniqlangan yoki qidiruvda topilgan qo'shiqni YouTube'dan MP3/video qilib yuboradi."""
    track = get_recognized_track(callback.data.split(":", 1)[1])
    if not track:
        await safe_answer_callback(callback, "So'rov muddati tugagan. Qaytadan qidiring yoki yuboring.", show_alert=True)
        return
    message = callback.message
    if not message:
        await safe_answer_callback(callback)
        return

    key = f"{kind}:{norm_text(track.search_query)}"
    label = " — ".join(filter(None, (track.artist, track.title)))
    icon, name = ("🎬", "Video") if kind == "video" else ("🎵", "MP3")
    if key in _file_ids:
        await safe_answer_callback(callback)
        if await _send_cached(message, key, kind, caption=f"{icon} <b>{esc(label)}</b>"):
            return

    user = await ensure_user(callback.from_user)
    if await _limit_reached(message, user):
        await safe_answer_callback(callback)
        return
    with _job(user) as free:
        if not free:
            await safe_answer_callback(callback, BUSY_TEXT, show_alert=True)
            return
        await safe_answer_callback(callback, "YouTube'dan qidirilmoqda...")
        status_msg = await message.answer(f"⏳ <b>{esc(label)}</b> — {name} yuklanmoqda...", parse_mode="HTML")

        downloaded = None
        try:
            downloaded = await search_and_download_youtube(track.search_query, media_type=kind, vip=vip.is_vip(user))
            # Matn bo'yicha erkin qidiruvda ijrochi noma'lum: topilgan natija nomini ko'rsatamiz
            title = track.title if track.artist else downloaded.title
            artist = track.artist or downloaded.artist
            caption = f"{icon} <b>{esc(artist)} — {esc(title)}</b>"
            file = FSInputFile(downloaded.file_path, filename=f"{artist} - {title}{downloaded.file_path.suffix}")
            duration = downloaded.duration_sec or None
            if kind == "video":
                if downloaded.webpage_url:
                    caption += f"\n🔗 <a href=\"{esc(downloaded.webpage_url)}\">YouTube'da ko'rish</a>"
                method = message.answer_video(
                    video=file, duration=duration, caption=caption, parse_mode="HTML", supports_streaming=True
                )
            else:
                method = message.answer_audio(
                    audio=file, title=title, performer=artist, duration=duration, caption=caption, parse_mode="HTML"
                )
            sent = await callback.bot(method, request_timeout=UPLOAD_TIMEOUT)
        except DownloadError as exc:
            await safe_edit_text(status_msg, f"❌ {exc}")
            return
        except Exception:
            logger.warning("YouTube'dan yuborishda xatolik", exc_info=True)
            await safe_edit_text(status_msg, f"❌ {name} yuborib bo'lmadi. Keyinroq urinib ko'ring.")
            return
        finally:
            if downloaded is not None:
                downloaded.cleanup()

        await vip.count_download(user)
        media = sent.video or sent.audio
        if media:
            _remember_file(key, media.file_id)
        await safe_delete(status_msg)


# --- KATALOG ---
@router.message(F.text == "🔥 Top-Chartlar")
async def show_top_charts(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    async with async_session() as session:
        tracks = (
            await session.scalars(
                select(Track)
                .where(Track.is_active.is_(True))
                .order_by(Track.plays_count.desc(), Track.id)
                .limit(PAGE_SIZE)
            )
        ).all()

    if not tracks:
        await message.answer("Hozircha treklar mavjud emas.")
        return

    await message.answer(
        "🔥 <b>Top-Chartlar</b> — eng ko'p tinglangan treklar:",
        parse_mode="HTML",
        reply_markup=tracks_inline_kb(list(tracks)),
    )


@router.message(F.text == "🆕 Yangi treklar")
async def show_new_tracks(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    async with async_session() as session:
        tracks = (
            await session.scalars(
                select(Track)
                .where(Track.is_active.is_(True))
                .order_by(Track.created_at.desc(), Track.id.desc())
                .limit(PAGE_SIZE)
            )
        ).all()

    if not tracks:
        await message.answer("Hozircha yangi treklar yo'q.")
        return

    await message.answer(
        "🆕 <b>Yangi treklar</b>:",
        parse_mode="HTML",
        reply_markup=tracks_inline_kb(list(tracks)),
    )


@router.message(F.text == "🎼 Janrlar")
async def show_genres(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    async with async_session() as session:
        genres = (
            await session.scalars(select(Genre).where(Genre.is_active.is_(True)).order_by(Genre.id))
        ).all()

    if not genres:
        await message.answer("Janrlar topilmadi.")
        return

    await message.answer(
        "🎼 <b>Janrni tanlang:</b>",
        parse_mode="HTML",
        reply_markup=genres_inline_kb(list(genres), prefix="genre"),
    )


@router.callback_query(F.data == "genres_back")
async def cb_genres_back(callback: CallbackQuery) -> None:
    async with async_session() as session:
        genres = (
            await session.scalars(select(Genre).where(Genre.is_active.is_(True)).order_by(Genre.id))
        ).all()
    await safe_edit_or_answer(
        callback,
        "🎼 <b>Janrni tanlang:</b>",
        reply_markup=genres_inline_kb(list(genres), prefix="genre"),
    )
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("genre:"))
async def cb_genre_tracks(callback: CallbackQuery) -> None:
    _, genre_id, *rest = callback.data.split(":")
    page = int(rest[0]) if rest else 0
    async with async_session() as session:
        genre = await session.get(Genre, int(genre_id))
        if not genre:
            await safe_answer_callback(callback, "Janr topilmadi.", show_alert=True)
            return
        tracks = (
            await session.scalars(
                select(Track)
                .where(Track.genre_id == genre.id, Track.is_active.is_(True))
                .order_by(Track.plays_count.desc(), Track.id)
                .offset(page * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).all()

    text = (
        f"🎼 <b>{esc(genre.name)}</b> janridagi treklar:"
        if tracks
        else f"🎼 <b>{esc(genre.name)}</b> janrida hozircha treklar yo'q."
    )
    await safe_edit_or_answer(
        callback,
        text,
        reply_markup=tracks_inline_kb(
            list(tracks[:PAGE_SIZE]),
            back_cb="genres_back",
            page_cb=f"genre:{genre.id}",
            page=page,
            has_next=len(tracks) > PAGE_SIZE,
        ),
    )
    await safe_answer_callback(callback)


# --- QIDIRUV ---
@router.message(F.text == "🔍 Musiqa qidirish")
async def start_search(message: Message, state: FSMContext) -> None:
    await ensure_user(message.from_user)
    await state.set_state(SearchStates.query)
    await message.answer(
        "🔍 Qo'shiq nomi yoki ijrochi ismini yozing (kamida 2 ta belgi):",
        reply_markup=cancel_kb(),
    )


@router.message(SearchStates.query, F.text)
async def process_search(message: Message, state: FSMContext) -> None:
    if not 2 <= len(message.text.strip()) <= MAX_QUERY_CHARS:
        await message.answer(
            f"2 tadan {MAX_QUERY_CHARS} tagacha belgi kiriting yoki «❌ Bekor qilish» tugmasini bosing."
        )
        return
    await state.clear()
    await run_search(message)


async def run_search(message: Message) -> None:
    query = message.text.strip()
    user = await ensure_user(message.from_user)

    needle = norm_text(query)
    async with async_session() as session:
        local_tracks = (
            await session.scalars(
                select(Track)
                .where(
                    Track.is_active.is_(True),
                    or_(
                        func.norm_text(Track.title).contains(needle, autoescape=True),
                        func.norm_text(Track.artist).contains(needle, autoescape=True),
                    ),
                )
                .order_by(Track.plays_count.desc())
                .limit(PAGE_SIZE)
            )
        ).all()

    external_tracks = await search_external_music(query, limit=5)

    await message.answer(
        f"🔎 «<b>{esc(query)}</b>» bo'yicha qidiruv natijalari:",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )

    if local_tracks:
        await message.answer(
            "🎵 <b>Tingla katalogidan:</b>",
            parse_mode="HTML",
            reply_markup=tracks_inline_kb(list(local_tracks)),
        )

    tokens = []
    if external_tracks:
        lines = ["🌍 <b>Global katalogdan</b> (MP3 olish uchun raqamni bosing):\n"]
        for idx, ext in enumerate(external_tracks, 1):
            tokens.append(store_recognized_track(RecognizedTrack(title=ext["title"], artist=ext["artist"])))
            lines.append(
                f"{idx}. <b>{esc(ext['artist'])}</b> — {esc(ext['title'])} ({fmt_duration(ext['duration_sec'])})\n"
                f"   ▶️ <a href=\"{esc(ext['audio_url'])}\">30 soniyalik namuna</a>"
            )
        text = "\n".join(lines)
    else:
        text = "🌍 Global katalogdan topilmadi. YouTube'dan izlab ko'ramizmi?"
    youtube_token = store_recognized_track(RecognizedTrack(title=query, artist=""))
    await message.answer(
        text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=search_results_kb(tokens, youtube_token),
    )


# --- HAVOLADAN AUDIO YUKLASH ---
@router.message(F.text == "📥 Havoladan yuklash")
async def start_download(message: Message, state: FSMContext) -> None:
    await ensure_user(message.from_user)
    await state.set_state(DownloadStates.url)
    await message.answer(
        "📥 <b>Havoladan audio yuklash</b>\n\n"
        "YouTube, Instagram, TikTok, SoundCloud yoki to'g'ridan-to'g'ri audio havolani yuboring:",
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(DownloadStates.url, F.text)
async def process_download_url(message: Message, state: FSMContext) -> None:
    url = extract_url(message.text)
    if not url:
        await message.answer("Bu havolaga o'xshamaydi. https:// bilan boshlanadigan havola yuboring.")
        return
    await state.clear()
    await run_download(message, url)


async def run_download(message: Message, url: str) -> None:
    """Oddiy foydalanuvchiga darhol MP3, VIP ga MP3 yoki video tanlovi."""
    user = await ensure_user(message.from_user)
    menu = main_menu_kb(user.is_admin)
    if not vip.is_vip(user):
        await _send_from_link(message, user, url, "audio")
        return
    if len(_links) >= MAX_CACHED_FILES:
        _links.pop(next(iter(_links)))
    token = uuid.uuid4().hex[:12]
    _links[token] = url
    await message.answer("🔗 Havola qabul qilindi.", reply_markup=menu)
    await message.answer("Qaysi formatda yuklaymiz?", reply_markup=link_format_kb(token))


@router.callback_query(F.data.startswith("lnk_"))
async def cb_link_format(callback: CallbackQuery) -> None:
    kind, _, token = callback.data.partition(":")
    url = _links.get(token)
    user = await ensure_user(callback.from_user)
    if not url or not callback.message:
        await safe_answer_callback(callback, "Havola muddati tugagan. Qaytadan yuboring.", show_alert=True)
        return
    if kind == "lnk_vid" and not vip.is_vip(user):
        await safe_answer_callback(callback, "Video yuklash faqat 💎 VIP uchun.", show_alert=True)
        return
    await safe_answer_callback(callback)
    await _send_from_link(callback.message, user, url, "video" if kind == "lnk_vid" else "audio")


async def _send_from_link(message: Message, user: User, url: str, kind: str) -> None:
    menu = main_menu_kb(user.is_admin)
    if await _limit_reached(message, user):
        await message.answer("Asosiy menyu:", reply_markup=menu)
        return
    with _job(user) as free:
        if not free:
            await message.answer(BUSY_TEXT, reply_markup=menu)
            return
        status_msg = await message.answer("⏳ Yuklab olinmoqda, biroz kuting...")
        downloaded = None
        try:
            downloaded = await download_from_url(url, kind, vip=vip.is_vip(user))
            file = FSInputFile(
                downloaded.file_path,
                filename=f"{downloaded.artist} - {downloaded.title}{downloaded.file_path.suffix}",
            )
            common = {
                "duration": downloaded.duration_sec or None,
                "caption": f"{'🎬' if kind == 'video' else '🎵'} <b>{esc(downloaded.title)}</b>\n👤 {esc(downloaded.artist)}",
                "parse_mode": "HTML",
                "reply_markup": menu,
            }
            if kind == "video":
                method = message.answer_video(video=file, supports_streaming=True, **common)
            else:
                method = message.answer_audio(
                    audio=file, title=downloaded.title, performer=downloaded.artist, **common
                )
            await message.bot(method, request_timeout=UPLOAD_TIMEOUT)
            await vip.count_download(user)
        except Exception as exc:
            if isinstance(exc, DownloadError):
                reason = str(exc)
            else:
                logger.warning("Havoladan yuklashda xatolik", exc_info=True)
                reason = "Yuklab bo'lmadi. Birozdan keyin qayta urinib ko'ring."
            await message.answer(f"❌ {reason}", reply_markup=menu)
        finally:
            if downloaded is not None:
                downloaded.cleanup()
        await safe_delete(status_msg)


# --- MATN -> OVOZ (TTS) ---
@router.message(F.text == "🎙 Matn → Ovoz")
async def start_tts(message: Message, state: FSMContext) -> None:
    await ensure_user(message.from_user)
    await state.set_state(TtsStates.voice)
    await message.answer(
        "🎙 <b>Matn → Ovoz (TTS)</b>\n\nOvoz turini tanlang:",
        parse_mode="HTML",
        reply_markup=tts_voices_kb(),
    )


@router.message(TtsStates.voice, F.text)
async def tts_voice_not_chosen(message: Message) -> None:
    await message.answer("Avval ovoz turini tanlang:", reply_markup=tts_voices_kb())


# Holatga bog'lanmagan: bot qayta ishga tushgandan keyin ham eski tugmalar ishlaydi
@router.callback_query(F.data.startswith("tts_voice:"))
async def cb_tts_voice(callback: CallbackQuery, state: FSMContext) -> None:
    voice = callback.data.split(":", 1)[1]
    if voice not in SUPPORTED_VOICES:
        voice = "uz-UZ-MadinaNeural"
    await state.set_state(TtsStates.text)
    await state.update_data(voice=voice)
    limit = _tts_limit(await ensure_user(callback.from_user))
    if callback.message:
        await callback.message.answer(
            f"🗣 Tanlandi: <b>{esc(SUPPORTED_VOICES[voice])}</b>\n\n"
            f"Endi ovozga aylantiriladigan matnni yuboring ({limit} belgigacha):",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
    await safe_answer_callback(callback)


@router.message(TtsStates.text, F.text)
async def process_tts_text(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    user = await ensure_user(message.from_user)
    limit = _tts_limit(user)
    if len(text) > limit:
        await message.answer(
            f"Matn {len(text)} belgi. {limit} belgigacha qisqartirib qayta yuboring.",
            reply_markup=None if vip.is_vip(user) else vip_offer_kb(),
        )
        return
    voice = (await state.get_data()).get("voice", "uz-UZ-MadinaNeural")
    menu = main_menu_kb(user.is_admin)

    with _job(user) as free:
        if not free:
            await message.answer(BUSY_TEXT)
            return
        await state.clear()
        status_msg = await message.answer("🎙 Ovoz yozilmoqda...")
        audio_path = None
        try:
            audio_path = await synthesize_speech(text, voice=voice)
            await message.answer_audio(
                audio=FSInputFile(audio_path, filename="tingla_tts.mp3"),
                title="Tingla TTS",
                performer=SUPPORTED_VOICES.get(voice, "Tingla Ovoz"),
                reply_markup=menu,
            )
        except Exception:
            logger.warning("TTS xatosi", exc_info=True)
            await message.answer(
                "❌ Ovoz yaratib bo'lmadi. Matn tanlangan tilda ekanini tekshirib, qayta urinib ko'ring.",
                reply_markup=menu,
            )
        finally:
            if audio_path:
                audio_path.unlink(missing_ok=True)
        await safe_delete(status_msg)


# --- TREK VA SEVIMLILAR ---
@router.callback_query(F.data.startswith("trk:"))
async def cb_play_track(callback: CallbackQuery) -> None:
    track_id = int(callback.data.split(":")[1])
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        track = await session.get(Track, track_id)
    if not track or not track.is_active:
        await safe_answer_callback(callback, "Trek topilmadi.", show_alert=True)
        return

    await safe_answer_callback(callback, "Yuklanmoqda...")
    if callback.message:
        await _send_track_audio(callback.message, track, user.id)


@router.callback_query(F.data.startswith("fav_tgl:"))
async def cb_toggle_favorite(callback: CallbackQuery) -> None:
    track_id = int(callback.data.split(":")[1])
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        existing = await session.scalar(
            select(Favorite).where(Favorite.user_id == user.id, Favorite.track_id == track_id)
        )
        if existing:
            await session.delete(existing)
            is_fav = False
            msg = "💔 Sevimlilardan olib tashlandi"
        else:
            session.add(Favorite(user_id=user.id, track_id=track_id))
            is_fav = True
            msg = "❤️ Sevimlilarga qo'shildi"
        try:
            await session.commit()
        except IntegrityError:  # tugma ikki marta tez bosilgan yoki trek bazada yo'q
            await safe_answer_callback(callback)
            return

    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_reply_markup(reply_markup=track_actions_kb(track_id, is_fav=is_fav))
        except TelegramAPIError:
            pass
    await safe_answer_callback(callback, msg)


async def _favorites_view(user_id: int, page: int) -> tuple[str, InlineKeyboardMarkup | None]:
    async with async_session() as session:
        tracks = (
            await session.scalars(
                select(Track)
                .join(Favorite, Favorite.track_id == Track.id)
                .where(Favorite.user_id == user_id, Track.is_active.is_(True))
                .order_by(Favorite.created_at.desc(), Favorite.id.desc())
                .offset(page * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
    if not tracks and page == 0:
        return "❤️ Sevimli treklaringiz ro'yxati hozircha bo'sh.", None
    kb = tracks_inline_kb(
        list(tracks[:PAGE_SIZE]), page_cb="fav_list", page=page, has_next=len(tracks) > PAGE_SIZE
    )
    return "❤️ <b>Sevimli treklaringiz:</b>", kb


@router.message(F.text == "❤️ Sevimlilarim")
async def show_favorites(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    text, kb = await _favorites_view(user.id, 0)
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("fav_list:"))
async def cb_favorites_page(callback: CallbackQuery) -> None:
    user = await ensure_user(callback.from_user)
    text, kb = await _favorites_view(user.id, int(callback.data.split(":")[1]))
    await safe_edit_or_answer(callback, text, reply_markup=kb)
    await safe_answer_callback(callback)


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Yordam")
async def show_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await ensure_user(message.from_user)
    await message.answer(
        f"🎧 <b>{esc(settings.APP_NAME)}</b> — musiqa va kino boti\n\n"
        "💡 <b>Eng tez yo'l:</b> qo'shiq nomini yozing, havola tashlang yoki video/ovoz yuboring — "
        "tugma bosish shart emas.\n\n"
        "• <b>🎬 Kino qidirish</b> — kino va seriallar: reyting, sana, treyler, qayerda ko'rish\n"
        "• <b>🎶 Videodan topish</b> — videodagi qo'shiqni topib, MP3 yoki YouTube videosini yuklaydi\n"
        "• <b>🔍 Musiqa qidirish</b> — bot katalogi, global baza va YouTube'dan qidiradi\n"
        "• <b>📥 Havoladan yuklash</b> — YouTube, Instagram, TikTok, SoundCloud'dan MP3\n"
        "• <b>🎙 Matn → Ovoz</b> — o'zbek, rus va ingliz ovozlari\n"
        "• <b>📂 Pleylistlarim</b> — pleylist yaratish, tahrirlash va o'chirish\n"
        "• <b>💎 VIP obuna</b> — cheksiz yuklash, havoladan video va alohida navbat\n\n"
        "<b>Cheklovlar:</b> yuboriladigan fayl 20 MB gacha, yuklab beriladigani 45 MB gacha.\n"
        "<b>Buyruqlar:</b> /start, /help, /vip, /lang (kino tili), /paysupport (to'lov bo'yicha yordam), /cancel",
        parse_mode="HTML",
    )
