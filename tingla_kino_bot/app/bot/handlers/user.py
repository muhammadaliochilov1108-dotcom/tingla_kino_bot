import logging
import tempfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy import or_, select, update
from sqlalchemy.orm import selectinload

from app.bot.keyboards import (
    cancel_kb,
    confirm_kb,
    external_tracks_kb,
    genres_inline_kb,
    main_menu_kb,
    playlist_view_kb,
    playlists_inline_kb,
    recognized_track_kb,
    track_actions_kb,
    tracks_inline_kb,
    tts_voices_kb,
)
from app.bot.states import DownloadStates, PlaylistStates, SearchStates, TtsStates
from app.bot.utils import (
    cb_ints,
    ensure_user,
    esc,
    fmt_duration,
    like_pattern,
    safe_answer_callback,
    safe_edit_or_answer,
)
from app.config import settings
from app.db.database import async_session
from app.db.models import Favorite, Genre, Playlist, PlaylistTrack, Track
from app.services.media_downloader import (
    download_audio_from_url,
    search_and_download_youtube,
    validate_public_url,
)
from app.services.music_search import search_external_music
from app.services.shazam_service import (
    RecognizedTrack,
    get_recognized_track,
    recognize_song_from_media,
    store_recognized_track,
)
from app.services.tts_service import MAX_TTS_CHARS, SUPPORTED_VOICES, synthesize_speech

logger = logging.getLogger(__name__)
router = Router(name="user_router")

MEDIA_DIR = Path(__file__).resolve().parents[2] / "media"
MAX_TG_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API getFile 20 MB chegarasi
MAX_LIST_TRACKS = 50  # bitta inline klaviaturadagi treklar soni

# Og'ir amallarni (yuklash, aniqlash) bir foydalanuvchi bir vaqtda faqat bittadan bajaradi
_busy_users: set[int] = set()


class _UserJob:
    """`async with _UserJob(uid) as ok:` — foydalanuvchi band bo'lsa ok=False."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        self.acquired = False

    async def __aenter__(self) -> bool:
        if self.user_id in _busy_users:
            return False
        _busy_users.add(self.user_id)
        self.acquired = True
        return True

    async def __aexit__(self, *exc) -> None:
        if self.acquired:
            _busy_users.discard(self.user_id)


BUSY_TEXT = "⏳ Oldingi so'rovingiz hali bajarilmoqda, biroz kuting."


def _media_document_filter(message: Message) -> bool:
    doc = message.document
    return bool(doc and (doc.mime_type or "").startswith(("audio/", "video/")))


async def _send_track_audio(target_message: Message, track: Track, user_id: int) -> None:
    async with async_session() as session:
        await session.execute(
            update(Track).where(Track.id == track.id).values(plays_count=Track.plays_count + 1)
        )
        is_fav = bool(
            await session.scalar(
                select(Favorite.id).where(Favorite.user_id == user_id, Favorite.track_id == track.id)
            )
        )
        await session.commit()

    caption = (
        f"🎵 <b>{esc(track.title)}</b>\n"
        f"👤 {esc(track.artist)} • ⏱ {fmt_duration(track.duration_sec)}"
    )
    kb = track_actions_kb(track.id, is_fav=is_fav)

    try:
        if track.audio_url.startswith("media/"):
            rel_path = track.audio_url.removeprefix("media/")
            local_file = MEDIA_DIR / rel_path
            if local_file.is_file():
                await target_message.answer_audio(
                    audio=FSInputFile(local_file, filename=f"{track.artist} - {track.title}{local_file.suffix}"),
                    title=track.title,
                    performer=track.artist,
                    duration=track.duration_sec,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
                return
        elif track.audio_url.startswith(("http://", "https://")):
            await target_message.answer_audio(
                audio=track.audio_url,
                title=track.title,
                performer=track.artist,
                duration=track.duration_sec,
                caption=caption,
                parse_mode="HTML",
                reply_markup=kb,
            )
            return
    except TelegramAPIError as exc:
        logger.warning("Audio yuborishda xatolik (track_id=%s): %s", track.id, exc)

    await target_message.answer(caption, parse_mode="HTML", reply_markup=kb)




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


@router.message(F.video | F.video_note | F.voice | F.audio | F.animation)
@router.message(_media_document_filter)
async def recognize_media_message(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await ensure_user(message.from_user)

    media = (
        message.video
        or message.video_note
        or message.voice
        or message.audio
        or message.animation
        or message.document
    )
    if not media:
        return

    if media.file_size and media.file_size > MAX_TG_DOWNLOAD_BYTES:
        await message.answer(
            "⚠️ Fayl hajmi 20 MB dan katta. Telegram cheklovi sababli 20 MB gacha bo'lgan video/audio yuboring "
            "yoki uning qisqa qismini kesib tashlang."
        )
        return

    async with _UserJob(message.from_user.id) as ok:
        if not ok:
            await message.answer(BUSY_TEXT)
            return
        await _recognize_and_reply(message, media, bot)


async def _recognize_and_reply(message: Message, media, bot: Bot) -> None:
    status_msg = await message.answer("🎧 Video/audiodagi musiqa tahlil qilinmoqda...")
    ext = ".mp4" if (message.video or message.video_note or message.animation) else ".ogg"
    file_name = getattr(media, "file_name", None)
    if (message.audio or message.document) and file_name:
        ext = Path(file_name).suffix or ".mp3"

    try:
        with tempfile.TemporaryDirectory(prefix="tingla_in_") as tmp_dir:
            media_path = Path(tmp_dir) / f"input{ext}"
            await bot.download(media, destination=media_path)
            recognized = await recognize_song_from_media(media_path)

        if not recognized:
            await status_msg.edit_text(
                "😔 Afsus, bu video/audiodan qo'shiqni aniqlab bo'lmadi. "
                "Musiqa aniqroq eshitiladigan qismini yuborib ko'ring."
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

        await status_msg.delete()
        if recognized.cover_url:
            try:
                await message.answer_photo(
                    photo=recognized.cover_url,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
                return
            except TelegramAPIError:
                pass
        await message.answer(caption, parse_mode="HTML", reply_markup=kb)
    except Exception:
        logger.exception("Qo'shiqni aniqlashda xatolik")
        await status_msg.edit_text("❌ Aniqlab bo'lmadi. Birozdan keyin qayta yuboring.")


@router.callback_query(F.data.startswith("shz_aud:"))
async def cb_shazam_download_audio(callback: CallbackQuery) -> None:
    token = callback.data.split(":", 1)[1]
    track = get_recognized_track(token)
    if not track:
        await safe_answer_callback(callback, "So'rov muddati tugagan. Videoni qayta yuboring.", show_alert=True)
        return

    if not callback.message:
        await safe_answer_callback(callback)
        return
    async with _UserJob(callback.from_user.id) as ok:
        if not ok:
            await safe_answer_callback(callback, BUSY_TEXT, show_alert=True)
            return
        await safe_answer_callback(callback, "YouTube'dan MP3 qidirilmoqda...")
        await _send_youtube_audio(callback.message, track)


async def _send_youtube_audio(target: Message, track: RecognizedTrack) -> None:
    status_msg = await target.answer(f"⏳ <b>{esc(track.search_query)}</b> MP3 yuklanmoqda...", parse_mode="HTML")

    downloaded = None
    try:
        downloaded = await search_and_download_youtube(track.search_query, media_type="audio")
        await target.answer_audio(
            audio=FSInputFile(
                downloaded.file_path,
                filename=f"{track.artist} - {track.title}{downloaded.file_path.suffix}",
            ),
            title=track.title,
            performer=track.artist,
            duration=downloaded.duration_sec or None,
            caption=f"🎵 <b>{esc(track.artist)} — {esc(track.title)}</b>",
            parse_mode="HTML",
        )
        await status_msg.delete()
    except Exception as exc:
        logger.warning("MP3 yuklashda xatolik: %s", exc)
        await status_msg.edit_text("❌ MP3 yuklab bo'lmadi. Keyinroq urinib ko'ring.")
    finally:
        if downloaded is not None:
            downloaded.cleanup()


@router.callback_query(F.data.startswith("shz_vid:"))
async def cb_shazam_download_video(callback: CallbackQuery) -> None:
    token = callback.data.split(":", 1)[1]
    track = get_recognized_track(token)
    if not track:
        await safe_answer_callback(callback, "So'rov muddati tugagan. Videoni qayta yuboring.", show_alert=True)
        return

    if not callback.message:
        await safe_answer_callback(callback)
        return
    async with _UserJob(callback.from_user.id) as ok:
        if not ok:
            await safe_answer_callback(callback, BUSY_TEXT, show_alert=True)
            return
        await safe_answer_callback(callback, "YouTube'dan video qidirilmoqda...")
        await _send_youtube_video(callback.message, track)


async def _send_youtube_video(target: Message, track: RecognizedTrack) -> None:
    status_msg = await target.answer(
        f"⏳ <b>{esc(track.search_query)}</b> YouTube videosi yuklanmoqda...", parse_mode="HTML"
    )

    downloaded = None
    try:
        downloaded = await search_and_download_youtube(track.search_query, media_type="video")
        yt_line = f"\n🔗 <a href=\"{esc(downloaded.webpage_url)}\">YouTube'da ko'rish</a>" if downloaded.webpage_url else ""
        await target.answer_video(
            video=FSInputFile(
                downloaded.file_path,
                filename=f"{track.artist} - {track.title}.mp4",
            ),
            duration=downloaded.duration_sec or None,
            caption=f"🎬 <b>{esc(track.artist)} — {esc(track.title)}</b>{yt_line}",
            parse_mode="HTML",
            supports_streaming=True,
        )
        await status_msg.delete()
    except Exception as exc:
        logger.warning("Video yuklashda xatolik: %s", exc)
        await status_msg.edit_text("❌ Video yuklab bo'lmadi (45 MB dan katta bo'lishi mumkin).")
    finally:
        if downloaded is not None:
            downloaded.cleanup()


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
                .limit(10)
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
                .limit(10)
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
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    genre_id = ids[0]
    async with async_session() as session:
        genre = await session.get(Genre, genre_id)
        if not genre:
            await safe_answer_callback(callback, "Janr topilmadi.", show_alert=True)
            return
        tracks = (
            await session.scalars(
                select(Track)
                .where(Track.genre_id == genre_id, Track.is_active.is_(True))
                .order_by(Track.plays_count.desc(), Track.id)
                .limit(MAX_LIST_TRACKS)
            )
        ).all()

    if not tracks:
        await safe_edit_or_answer(
            callback,
            f"🎼 <b>{esc(genre.name)}</b> janrida hozircha treklar yo'q.",
            reply_markup=tracks_inline_kb([], back_cb="genres_back"),
        )
    else:
        await safe_edit_or_answer(
            callback,
            f"🎼 <b>{esc(genre.name)}</b> janridagi treklar:",
            reply_markup=tracks_inline_kb(list(tracks), back_cb="genres_back"),
        )
    await safe_answer_callback(callback)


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
    query = (message.text or "").strip()
    if len(query) < 2:
        await message.answer("Kamida 2 ta belgi kiriting yoki «❌ Bekor qilish» tugmasini bosing.")
        return

    user = await ensure_user(message.from_user)
    await state.clear()

    query = query[:100]
    pattern = like_pattern(query)
    async with async_session() as session:
        local_tracks = (
            await session.scalars(
                select(Track)
                .where(
                    Track.is_active.is_(True),
                    or_(
                        Track.title.ilike(pattern, escape="\\"),
                        Track.artist.ilike(pattern, escape="\\"),
                    ),
                )
                .order_by(Track.plays_count.desc())
                .limit(10)
            )
        ).all()

    external_tracks = await search_external_music(query, limit=8)

    if not local_tracks and not external_tracks:
        await message.answer(
            f"😔 «<b>{esc(query)}</b>» bo'yicha hech narsa topilmadi.",
            parse_mode="HTML",
            reply_markup=main_menu_kb(user.is_admin),
        )
        return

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

    if external_tracks:
        lines = ["🌍 <b>Global katalogdan:</b>\n"]
        tokens: list[tuple[int, str]] = []
        for idx, ext in enumerate(external_tracks, 1):
            dur = fmt_duration(ext.get("duration_sec", 30))
            audio_link = ext.get("audio_url", "")
            lines.append(
                f"{idx}. <b>{esc(ext['artist'])}</b> — {esc(ext['title'])} ({dur})\n"
                f"   ▶️ <a href=\"{esc(audio_link)}\">30 soniyalik namuna</a>"
            )
            token = store_recognized_track(
                RecognizedTrack(title=ext["title"], artist=ext["artist"], cover_url=ext.get("cover_url") or None)
            )
            tokens.append((idx, token))
        lines.append("\n🎧 To'liq MP3 yuklash uchun raqamni bosing:")
        await message.answer(
            "\n".join(lines),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=external_tracks_kb(tokens),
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
    url = (message.text or "").strip()
    user = await ensure_user(message.from_user)
    try:
        validate_public_url(url)
    except ValueError as exc:
        await message.answer(f"⚠️ {esc(str(exc))}\nIltimos, to'g'ri havola yuboring:", parse_mode="HTML")
        return

    async with _UserJob(message.from_user.id) as ok:
        if not ok:
            await message.answer(BUSY_TEXT)
            return
        await _download_and_send(message, state, url, user.is_admin)


async def _download_and_send(message: Message, state: FSMContext, url: str, is_admin: bool) -> None:
    status_msg = await message.answer("⏳ Audio yuklab olinmoqda, biroz kuting...")

    downloaded = None
    try:
        downloaded = await download_audio_from_url(url)
        await state.clear()
        await message.answer_audio(
            audio=FSInputFile(
                downloaded.file_path,
                filename=f"{downloaded.artist} - {downloaded.title}{downloaded.file_path.suffix}",
            ),
            title=downloaded.title,
            performer=downloaded.artist,
            duration=downloaded.duration_sec or None,
            caption=f"🎵 <b>{esc(downloaded.title)}</b>\n👤 {esc(downloaded.artist)}",
            parse_mode="HTML",
            reply_markup=main_menu_kb(is_admin),
        )
        await status_msg.delete()
    except Exception as exc:
        await state.clear()
        logger.warning("Havoladan yuklashda xatolik: %s", exc)
        await status_msg.edit_text("❌ Yuklab bo'lmadi. Havola ochiq va fayl 45 MB dan kichik ekanini tekshiring.")
        await message.answer("Asosiy menyu:", reply_markup=main_menu_kb(is_admin))
    finally:
        if downloaded is not None:
            downloaded.cleanup()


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


@router.callback_query(TtsStates.voice, F.data.startswith("tts_voice:"))
async def cb_tts_voice(callback: CallbackQuery, state: FSMContext) -> None:
    voice = callback.data.split(":", 1)[1]
    if voice not in SUPPORTED_VOICES:
        voice = "uz-UZ-MadinaNeural"
    await state.update_data(voice=voice)
    await state.set_state(TtsStates.text)
    if callback.message:
        await callback.message.answer(
            f"🗣 Tanlandi: <b>{esc(SUPPORTED_VOICES[voice])}</b>\n\n"
            f"Endi ovozga aylantiriladigan matnni yuboring ({MAX_TTS_CHARS} belgigacha):",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
    await safe_answer_callback(callback)


@router.message(TtsStates.text, F.text)
async def process_tts_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    voice = data.get("voice", "uz-UZ-MadinaNeural")
    text = (message.text or "").strip()
    user = await ensure_user(message.from_user)
    if not text:
        await message.answer("Matn bo'sh bo'lmasligi kerak.")
        return
    if len(text) > MAX_TTS_CHARS:
        await message.answer(
            f"⚠️ Matn juda uzun ({len(text)} belgi). Iltimos, {MAX_TTS_CHARS} belgigacha qisqartirib yuboring."
        )
        return

    status_msg = await message.answer("🎙 Ovoz yozilmoqda...")
    audio_path = None
    try:
        audio_path = await synthesize_speech(text, voice=voice)
        await state.clear()
        await message.answer_audio(
            audio=FSInputFile(audio_path, filename="tingla_tts.mp3"),
            title="Tingla TTS",
            performer=SUPPORTED_VOICES.get(voice, "Tingla Ovoz"),
            reply_markup=main_menu_kb(user.is_admin),
        )
        await status_msg.delete()
    except Exception as exc:
        await state.clear()
        logger.warning("Xatolik: %s", exc)
        await status_msg.edit_text("❌ Ovoz yaratib bo'lmadi. Birozdan keyin qayta urinib ko'ring.")
        await message.answer("Asosiy menyu:", reply_markup=main_menu_kb(user.is_admin))
    finally:
        if audio_path and audio_path.exists():
            audio_path.unlink(missing_ok=True)


@router.callback_query(F.data.startswith("trk:"))
async def cb_play_track(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    track_id = ids[0]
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
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    track_id = ids[0]
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        track = await session.get(Track, track_id)
        if not track or not track.is_active:
            await safe_answer_callback(callback, "Trek topilmadi.", show_alert=True)
            return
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
        await session.commit()

    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=track_actions_kb(track_id, is_fav=is_fav))
        except TelegramAPIError:
            pass
    await safe_answer_callback(callback, msg)


@router.message(F.text == "❤️ Sevimlilarim")
async def show_favorites(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    async with async_session() as session:
        favs = (
            await session.scalars(
                select(Favorite)
                .where(Favorite.user_id == user.id)
                .options(selectinload(Favorite.track))
                .order_by(Favorite.created_at.desc(), Favorite.id.desc())
            )
        ).all()
    tracks = [f.track for f in favs if f.track and f.track.is_active][:MAX_LIST_TRACKS]
    if not tracks:
        await message.answer("❤️ Sevimli treklaringiz ro'yxati hozircha bo'sh.")
        return

    await message.answer(
        "❤️ <b>Sevimli treklaringiz:</b>",
        parse_mode="HTML",
        reply_markup=tracks_inline_kb(tracks),
    )


@router.message(F.text == "📂 Pleylistlarim")
async def show_playlists(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    async with async_session() as session:
        playlists = (
            await session.scalars(
                select(Playlist).where(Playlist.user_id == user.id).order_by(Playlist.created_at.desc())
            )
        ).all()

    await message.answer(
        "📂 <b>Pleylistlaringiz:</b>" if playlists else "📂 Sizda hali pleylist yo'q. Yangisini yarating:",
        parse_mode="HTML",
        reply_markup=playlists_inline_kb(list(playlists)),
    )


@router.callback_query(F.data == "pl_list")
async def cb_playlist_list(callback: CallbackQuery) -> None:
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        playlists = (
            await session.scalars(
                select(Playlist).where(Playlist.user_id == user.id).order_by(Playlist.created_at.desc())
            )
        ).all()
    await safe_edit_or_answer(
        callback,
        "📂 <b>Pleylistlaringiz:</b>",
        reply_markup=playlists_inline_kb(list(playlists)),
    )
    await safe_answer_callback(callback)


@router.callback_query(F.data == "pl_new")
async def cb_new_playlist(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(PlaylistStates.title)
    if callback.message:
        await callback.message.answer("✨ Yangi pleylist nomini kiriting:", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(PlaylistStates.title, F.text)
async def process_new_playlist(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if len(title) < 2 or len(title) > 100:
        await message.answer("Pleylist nomi 2 dan 100 tagacha belgidan iborat bo'lishi kerak.")
        return

    user = await ensure_user(message.from_user)
    await state.clear()
    async with async_session() as session:
        pl = Playlist(user_id=user.id, title=title)
        session.add(pl)
        await session.commit()

    await message.answer(
        f"✅ <b>{esc(title)}</b> pleylisti yaratildi!",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )


@router.callback_query(F.data.startswith("pl_open:"))
async def cb_open_playlist(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    pl_id = ids[0]
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        pl = await session.scalar(
            select(Playlist)
            .where(Playlist.id == pl_id, Playlist.user_id == user.id)
            .options(selectinload(Playlist.items).selectinload(PlaylistTrack.track))
        )
    if not pl:
        await safe_answer_callback(callback, "Pleylist topilmadi.", show_alert=True)
        return

    tracks = [item.track for item in pl.items if item.track and item.track.is_active][:MAX_LIST_TRACKS]
    text = f"📂 <b>{esc(pl.title)}</b>"
    text += f" — {len(tracks)} ta trek" if tracks else "\n\nBu pleylist hozircha bo'sh."
    await safe_edit_or_answer(callback, text, reply_markup=playlist_view_kb(tracks, pl.id))
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_pick:"))
async def cb_pick_playlist(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    track_id = ids[0]
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        playlists = (
            await session.scalars(
                select(Playlist).where(Playlist.user_id == user.id).order_by(Playlist.created_at.desc())
            )
        ).all()

    if not playlists:
        await safe_answer_callback(callback, "Avval «📂 Pleylistlarim» bo'limida pleylist yarating.", show_alert=True)
        return

    if callback.message:
        await callback.message.answer(
            "➕ Qaysi pleylistga qo'shamiz?",
            reply_markup=playlists_inline_kb(list(playlists), track_id_to_add=track_id),
        )
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_add:"))
async def cb_add_to_playlist(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data, count=2)
    if not ids:
        await safe_answer_callback(callback)
        return
    pl_id, track_id = ids
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        pl = await session.scalar(select(Playlist).where(Playlist.id == pl_id, Playlist.user_id == user.id))
        if not pl:
            await safe_answer_callback(callback, "Pleylist topilmadi.", show_alert=True)
            return
        track = await session.get(Track, track_id)
        if not track or not track.is_active:
            await safe_answer_callback(callback, "Trek topilmadi.", show_alert=True)
            return
        exists = await session.scalar(
            select(PlaylistTrack).where(PlaylistTrack.playlist_id == pl_id, PlaylistTrack.track_id == track_id)
        )
        if exists:
            await safe_answer_callback(callback, f"ℹ️ Bu trek «{pl.title}» pleylistida allaqachon bor.")
            return
        session.add(PlaylistTrack(playlist_id=pl_id, track_id=track_id))
        await session.commit()

    await safe_answer_callback(callback, f"✅ «{pl.title}» pleylistiga qo'shildi!")


@router.callback_query(F.data.startswith("pl_del:"))
async def cb_delete_playlist_ask(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    await safe_edit_or_answer(
        callback,
        "🗑 Pleylistni o'chirishni tasdiqlaysizmi?",
        reply_markup=confirm_kb(f"pl_delok:{ids[0]}", f"pl_open:{ids[0]}"),
    )
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_delok:"))
async def cb_delete_playlist(callback: CallbackQuery) -> None:
    ids = cb_ints(callback.data)
    if not ids:
        await safe_answer_callback(callback)
        return
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        pl = await session.scalar(select(Playlist).where(Playlist.id == ids[0], Playlist.user_id == user.id))
        if pl:
            await session.delete(pl)
            await session.commit()
        playlists = (
            await session.scalars(
                select(Playlist).where(Playlist.user_id == user.id).order_by(Playlist.created_at.desc())
            )
        ).all()
    await safe_edit_or_answer(
        callback,
        "✅ Pleylist o'chirildi.\n\n📂 <b>Pleylistlaringiz:</b>",
        reply_markup=playlists_inline_kb(list(playlists)),
    )
    await safe_answer_callback(callback, "Pleylist o'chirildi")


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Yordam")
async def show_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    await message.answer(
        f"🎧 <b>{esc(settings.APP_NAME)}</b> — musiqa va kino Telegram boti\n\n"
        "• <b>🎬 Kino qidirish</b> — kino nomini yozing: reyting, rejissyor, treyler va qonuniy ko'rish havolasi\n"
        "• <b>🎶 Videodan topish</b> — video, dumaloq video yoki ovoz yuboring, bot qo'shiqni topib MP3 yoki YouTube videosini yuklaydi\n"
        "• <b>🔍 Musiqa qidirish</b> — mahalliy katalog va global bazadan qidirish, to'liq MP3 yuklash\n"
        "• <b>📥 Havoladan yuklash</b> — YouTube, Instagram, TikTok, SoundCloud'dan MP3 yuklash\n"
        "• <b>🎙 Matn → Ovoz</b> — matnni o'zbek, rus va ingliz ovozlariga o'girish\n"
        "• <b>❤️ Sevimlilar / 📂 Pleylistlar</b> — trekni tinglab, tugmalar orqali saqlang\n\n"
        "<b>Buyruqlar:</b>\n"
        "/start — bosh menyu\n"
        "/lang — kino bo'limi tilini almashtirish\n"
        "/cancel — joriy amalni bekor qilish",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )
