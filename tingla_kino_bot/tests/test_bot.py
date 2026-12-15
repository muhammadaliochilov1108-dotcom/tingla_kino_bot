import asyncio
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import Audio, InaccessibleMessage, Chat, MessageEntity, Voice
from sqlalchemy import func, select

from app.bot.handlers import admin, user
from app.bot.utils import ensure_user, user_job
from app.db.database import async_session
from app.db.models import Favorite, Genre, Playlist, PlaylistTrack, Track
from app.kino import cards
from app.kino import handlers as kino
from app.services.media_downloader import DownloadedAudio, DownloadError
from app.services.shazam_service import RecognizedTrack

pytestmark = pytest.mark.asyncio
ADMIN_ID = 111222333  # conftest.py dagi ADMIN_IDS
METHOD = SendMessage(chat_id=1, text="x")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    async def itunes(query, limit=8):
        return []

    monkeypatch.setattr(user, "search_external_music", itunes)


async def scalar(query):
    async with async_session() as session:
        return await session.scalar(query)


async def test_every_menu_button_and_command_answers(client, texts):
    for text in ("/start", "/help", "/cancel", "/lang", "🎶 Videodan topish", "🔥 Top-Chartlar", "🆕 Yangi treklar",
                 "🎼 Janrlar", "❤️ Sevimlilarim", "📂 Pleylistlarim", "ℹ️ Yordam", "🔍 Musiqa qidirish",
                 "📥 Havoladan yuklash", "🎙 Matn → Ovoz", "🎬 Kino qidirish"):
        out = texts(await client.send(text))
        assert out.strip() and "Texnik xatolik" not in out, text


async def test_command_leaves_current_section(client, texts):
    await client.send("🔍 Musiqa qidirish")
    assert "Choose a language" in texts(await client.send("/lang"))


async def test_search_ignores_case_wildcards_and_apostrophes(client, texts):
    async with async_session() as session:
        session.add(Track(genre_id=1, title="Юрагим", artist="Gʻayrat", audio_url="https://e.uz/a.mp3", cover_url=""))
        await session.commit()
    assert "Юрагим" in texts(await client.send("ЮРАГИМ"))
    assert "Юрагим" in texts(await client.send("g'ayrat"))
    assert "trk:" not in texts(await client.send("%%"))


async def test_external_results_are_downloadable(client, texts, monkeypatch, tmp_path):
    async def itunes(query, limit=8):
        return [{"title": "Song", "artist": "Band", "duration_sec": 60, "audio_url": "https://e.uz/p.m4a"}]

    async def download(query, media_type="audio", vip=False):
        assert query == "Band - Song"
        (tmp_path / "dl").mkdir()
        path = tmp_path / "dl" / "a.mp3"
        path.write_bytes(b"x")
        return DownloadedAudio(path, tmp_path / "dl", "t", "a", 60)

    monkeypatch.setattr(user, "search_external_music", itunes)
    monkeypatch.setattr(user, "search_and_download_youtube", download)
    calls = await client.send("song")
    data = calls[-1].reply_markup.inline_keyboard[0][0].callback_data
    names = [type(c).__name__ for c in await client.press(data)]
    assert names == ["AnswerCallbackQuery", "SendMessage", "SendAudio", "DeleteMessage"]
    assert not (tmp_path / "dl").exists()


async def test_plain_link_is_downloaded_and_error_explained(client, texts, monkeypatch):
    seen = []

    async def download(url, kind, vip=False):
        seen.append(url)
        raise DownloadError("Media yopiq.")

    monkeypatch.setattr(user, "download_from_url", download)
    assert "❌ Media yopiq." in texts(await client.send("mana https://youtu.be/abc"))
    assert seen == ["https://youtu.be/abc"]


async def test_recognition_success_and_failure(client, texts, monkeypatch):
    async def fake_download(*args, **kwargs):
        pass

    async def found(path):
        return RecognizedTrack("Song <1>", "Band")

    async def broken(path):
        raise RuntimeError("ffmpeg")

    monkeypatch.setattr(type(client.bot), "download", fake_download)
    voice = Voice(file_id="f", file_unique_id="u", duration=5)
    monkeypatch.setattr(user, "recognize_song_from_media", found)
    out = texts(await client.send(voice=voice))
    assert "Song &lt;1&gt;" in out and "shz_vid:" in out
    monkeypatch.setattr(user, "recognize_song_from_media", broken)
    assert "Aniqlab bo'lmadi" in texts(await client.send(voice=voice))


async def test_busy_user_gets_notice(client, texts):
    await client.send("/start")
    with user_job(1):
        assert "hali bajarilmoqda" in texts(await client.send("https://youtu.be/abc"))


async def test_track_play_counts_only_when_sent(client, texts):
    plays = select(Track.plays_count).where(Track.id == 1)
    before = await scalar(plays)
    await client.press("trk:1")
    assert await scalar(plays) == before + 1
    client.fail("SendAudio", TelegramBadRequest(METHOD, "bad"))
    assert "mavjud emas" in texts(await client.press("trk:1"))
    assert await scalar(plays) == before + 1


async def test_favorites_paginate_and_toggle(client, texts):
    async with async_session() as session:
        session.add_all(Track(genre_id=1, title=f"T{i}", artist="A", audio_url="x", cover_url="") for i in range(15))
        await session.commit()
        ids = list(await session.scalars(select(Track.id)))
    for track_id in ids:
        await client.press(f"fav_tgl:{track_id}")
    first = texts(await client.send("❤️ Sevimlilarim"))
    assert first.count("trk:") == 10 and "fav_list:1" in first
    assert texts(await client.press("fav_list:2")).count("trk:") == len(ids) - 20
    await client.press("fav_tgl:1")
    assert await scalar(select(func.count(Favorite.id))) == len(ids) - 1
    await client.press("fav_tgl:999999")  # mavjud bo'lmagan trek xatoga olib kelmaydi
    assert await scalar(select(func.count(Favorite.id))) == len(ids) - 1


async def test_playlist_lifecycle(client, texts):
    await client.press("pl_new:1")
    assert "unga qo'shildi" in texts(await client.send("Sevgi"))
    pl_id = await scalar(select(Playlist.id))
    assert "allaqachon bor" in texts(await client.press(f"pl_add:{pl_id}:1"))
    assert "trk:1" in texts(await client.press(f"pl_open:{pl_id}"))

    for data in (f"pl_open:{pl_id}", f"pl_rm:{pl_id}:1:0", f"pl_delok:{pl_id}"):  # begona foydalanuvchi
        assert "topilmadi" in texts(await client.press(data, uid=2))
    assert await scalar(select(func.count(PlaylistTrack.id))) == 1

    assert "Pleylist bo'sh" in texts(await client.press(f"pl_rm:{pl_id}:1:0"))
    await client.press(f"pl_del:{pl_id}")
    await client.press(f"pl_delok:{pl_id}")
    assert await scalar(select(func.count(Playlist.id))) == 0


async def test_old_messages_and_stale_buttons(client, texts):
    old = InaccessibleMessage(chat=Chat(id=1, type="private"), message_id=5, date=0)
    assert "Janrni tanlang" in texts(await client.press("genres_back", message=old))
    assert "qo'shildi" in texts(await client.press("fav_tgl:1", message=old))
    assert "eskirgan" in texts(await client.press("unknown"))


async def test_bot_is_silent_in_groups(client):
    assert await client.send("salom hammaga", chat_type="group") == []


async def test_parallel_first_messages_create_one_user(client):
    tg = SimpleNamespace(id=77, full_name="A", username="a")
    users = await asyncio.gather(*(ensure_user(tg) for _ in range(5)))
    assert len({u.id for u in users}) == 1
    tg.username = "new"
    assert (await ensure_user(tg)).username == "new"


async def test_tts_too_long_keeps_state(client, texts, monkeypatch, tmp_path):
    async def speech(text, voice):
        path = tmp_path / "a.mp3"
        path.write_bytes(b"x")
        return path

    monkeypatch.setattr(user, "synthesize_speech", speech)
    await client.press("tts_voice:uz-UZ-SardorNeural")
    assert "qisqartirib" in texts(await client.send("a" * 1501))
    assert "SendAudio" in [type(c).__name__ for c in await client.send("salom")]


# --- ADMIN ---
async def test_admin_is_protected(client, texts):
    assert "boshqaruv" not in texts(await client.send("/admin"))
    await client.press("adm_del_trk:1")
    assert await scalar(select(Track.is_active).where(Track.id == 1))
    assert "boshqaruv" in texts(await client.send("/admin", uid=ADMIN_ID))


async def test_admin_adds_genre_and_track(client, texts):
    async def send(text=None, **kw):
        return texts(await client.send(text, uid=ADMIN_ID, **kw))

    await client.press("adm:add_genre", uid=ADMIN_ID)
    assert "allaqachon bor" in await send("Lo-Fi & Chill")
    assert "qo'shildi" in await send("Maqom")
    genre_id = await scalar(select(Genre.id).where(Genre.name == "Maqom"))

    await client.press("adm:add_track", uid=ADMIN_ID)
    await client.press(f"adm_genre:{genre_id}", uid=ADMIN_ID)
    await send("Nomi")
    await send("Ijrochi")
    assert "Audio fayl" in await send(voice=Voice(file_id="f", file_unique_id="u", duration=5))
    big = Audio(file_id="f", file_unique_id="u", duration=5, file_size=30 * 1024 * 1024)
    assert "20 MB" in await send(audio=big)
    assert "taqiqlangan" in await send("http://127.0.0.1/a.mp3")
    await send("https://example.com/a.mp3")
    assert "Yangi trek qo'shildi" in await send("⏭ O'tkazib yuborish")
    assert await scalar(select(Track.genre_id).where(Track.title == "Nomi")) == genre_id


async def test_admin_delete_and_restore(client, texts):
    await client.send("/start", uid=ADMIN_ID)
    active = select(Track.is_active).where(Track.id == 1)
    assert "adm_rst_trk:1" in texts(await client.press("adm_del_trk:1:0", uid=ADMIN_ID))
    assert not await scalar(active)
    await client.press("adm_rst_trk:1", uid=ADMIN_ID)
    assert await scalar(active)
    assert "24 soatda +1," in texts(await client.press("adm:stats", uid=ADMIN_ID))


async def test_broadcast(client, texts):
    for uid in (1, 2, 3):
        await client.send("/start", uid=uid)

    async def broadcast(**kw):
        await client.press("adm:broadcast", uid=ADMIN_ID)
        await client.send(uid=ADMIN_ID, **kw)
        await client.press("adm_bc:send", uid=ADMIN_ID)
        start = len(client.session.calls)
        await asyncio.gather(*admin._background_tasks)
        return client.session.calls[start:]

    calls = await broadcast(text="<b>Salom</b>")
    assert [c.text for c in calls[:4]] == ["<b>Salom</b>"] * 4
    assert "Yuborildi: 4" in calls[-1].text

    await client.press("adm:broadcast", uid=ADMIN_ID)
    bold = [MessageEntity(type="bold", offset=0, length=5)]
    assert "CopyMessage" in [type(c).__name__ for c in await client.send("Salom", uid=ADMIN_ID, entities=bold)]
    client.fail("CopyMessage", TelegramForbiddenError(METHOD, "blocked"))
    await client.press("adm_bc:send", uid=ADMIN_ID)
    await asyncio.gather(*admin._background_tasks)
    assert "bloklagan: 1" in client.session.calls[-1].text


# --- KINO ---
async def test_kino_search_cards_and_trending(client, texts, monkeypatch):
    async def tmdb(path, **params):
        if path in ("/search/multi", "/trending/all/week"):
            return {"results": [
                {"media_type": "person", "id": 9, "name": "Aktyor"},
                {"media_type": "tv", "id": 5, "name": "Dark", "first_air_date": "2017-12-01"},
                {"media_type": "movie", "id": 7, "title": "Coco", "release_date": "2017-10-27"},
            ]}
        if path == "/tv/5":
            return {"id": 5, "name": "Dark", "first_air_date": "2017-12-01", "number_of_seasons": 3,
                    "number_of_episodes": 26, "created_by": [{"name": "Baran"}], "vote_count": 2, "vote_average": 8.4}
        assert path == "/movie/7"
        return {"id": 7, "title": "Coco", "runtime": 105, "genres": [{"name": "Family"}]}

    monkeypatch.setattr(kino, "tmdb", tmdb)
    monkeypatch.setattr(cards, "tmdb", tmdb)
    await client.send("🎬 Kino qidirish")
    assert "Kino yoki serial" in texts(await client.press("kino_lang:uz"))
    out = texts(await client.send("dark"))
    assert "Dark" in out and "Fasllar: 3 (26 qism)" in out and "Baran" in out
    assert "kino_m:movie:7" in out and "Aktyor" not in out
    assert "105 daqiqa" in texts(await client.press("kino_m:7"))  # eski formatdagi tugma
    assert "kino_m:tv:5" in texts(await client.press("kino_trend"))
