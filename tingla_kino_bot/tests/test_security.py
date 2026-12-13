from app.bot.utils import fmt_duration
from app.services.media_downloader import validate_public_url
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
