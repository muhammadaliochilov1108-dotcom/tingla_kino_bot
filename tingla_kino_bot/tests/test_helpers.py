import pytest

from app.bot.keyboards import MENU_BUTTONS, external_tracks_kb
from app.bot.utils import cb_ints, fmt_duration, like_pattern
from app.services.shazam_service import _track_from_shazam_payload


def test_fmt_duration_hours_and_none():
    assert fmt_duration(None) == "0:00"
    assert fmt_duration(3725) == "1:02:05"


def test_cb_ints():
    assert cb_ints("trk:5") == [5]
    assert cb_ints("pl_add:3:9", count=2) == [3, 9]
    assert cb_ints("trk:abc") is None
    assert cb_ints("trk") is None
    assert cb_ints(None) is None


def test_like_pattern_escapes_wildcards():
    assert like_pattern("100%_a") == "%100\\%\\_a%"


def test_menu_buttons_contain_admin_and_kino():
    assert "🔐 Admin panel" in MENU_BUTTONS
    assert "🎬 Kino qidirish" in MENU_BUTTONS


def test_external_tracks_kb_rows_of_five():
    kb = external_tracks_kb([(i, f"tok{i}") for i in range(1, 8)])
    assert [len(r) for r in kb.inline_keyboard] == [5, 2]
    assert kb.inline_keyboard[0][0].callback_data == "shz_aud:tok1"


def test_shazam_payload_parsing():
    payload = {
        "track": {
            "title": "Song",
            "subtitle": "Artist",
            "images": {"coverart": "https://x/c.jpg"},
            "sections": [{"metadata": [{"title": "Album", "text": "Albom"}]}],
            "url": "https://shazam/x",
        }
    }
    track = _track_from_shazam_payload(payload)
    assert track.search_query == "Artist - Song"
    assert track.album == "Albom"
    assert _track_from_shazam_payload({}) is None


@pytest.mark.asyncio
async def test_kino_lang_roundtrip():
    from app.db.database import init_db
    from app.kino.database import _cache, get_lang, set_lang

    await init_db()
    await set_lang(42, "ru")
    _cache.clear()
    assert await get_lang(42) == "ru"
    await set_lang(42, "en")
    _cache.clear()
    assert await get_lang(42) == "en"
