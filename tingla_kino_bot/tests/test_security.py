import httpx

from app.bot.utils import extract_url, fmt_duration
from app.config import BASE_DIR, Settings
from app.services import media_downloader
from app.services.media_downloader import MAX_FILE_BYTES, DownloadError, pick_audio_bitrate, validate_public_url
from app.services.shazam_service import RecognizedTrack, get_recognized_track, store_recognized_track
import pytest


def test_fmt_duration():
    assert fmt_duration(0) == "0:00"
    assert fmt_duration(65) == "1:05"
    assert fmt_duration(215) == "3:35"


def test_validate_public_url():
    assert validate_public_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ").startswith("https://")
    with pytest.raises(ValueError):
        validate_public_url("http://127.0.0.1:8000/secret.mp3")
    with pytest.raises(ValueError):
        validate_public_url("ftp://example.com/song.mp3")


def test_recognized_track_cache():
    track = RecognizedTrack(title="Samarkand", artist="Azizbek")
    token = store_recognized_track(track)
    assert len(token) <= 16
    loaded = get_recognized_track(token)
    assert loaded is not None
    assert loaded.search_query == "Azizbek - Samarkand"


def test_more_blocked_urls():
    for url in ("http://10.0.0.5/a.mp3", "http://[::1]/a.mp3", "http://localhost/a", "http://169.254.169.254/", "https://"):
        with pytest.raises(ValueError):
            validate_public_url(url)


def test_audio_bitrate_fits_telegram_limit():
    assert pick_audio_bitrate(200) == 192
    for duration in (2400, 3600, 5400):
        assert duration * pick_audio_bitrate(duration) * 1000 / 8 < MAX_FILE_BYTES
    with pytest.raises(DownloadError):
        pick_audio_bitrate(4 * 3600)


async def test_redirect_to_internal_network_is_blocked(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret.mp3"})

    real = httpx.AsyncClient
    monkeypatch.setattr(media_downloader.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(media_downloader, "_check_resolved_host", lambda url: None)
    with pytest.raises(ValueError):
        await media_downloader._direct_download("https://example.com/a.mp3", tmp_path)


def test_extract_url():
    assert extract_url("qarang: https://youtu.be/x?a=1 zo'r") == "https://youtu.be/x?a=1"
    assert extract_url("youtu.be/x") == "https://youtu.be/x"
    assert extract_url("AC/DC Thunderstruck") is None


def test_relative_sqlite_path_is_anchored_to_project():
    url = Settings(BOT_TOKEN="x", DATABASE_URL="sqlite+aiosqlite:///./a.db").DATABASE_URL
    assert url == f"sqlite+aiosqlite:///{(BASE_DIR / 'a.db').as_posix()}"
