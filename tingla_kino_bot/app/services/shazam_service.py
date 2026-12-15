import asyncio
import base64
import hashlib
import hmac
import logging
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx
from shazamio_core import Recognizer

from app.config import settings
from app.services.ffmpeg import get_ffmpeg

logger = logging.getLogger(__name__)

_RECOGNIZED_CACHE: dict[str, tuple[float, "RecognizedTrack"]] = {}
CACHE_TTL_SECONDS = 3600  # 1 soat
MIN_SNIPPET_BYTES = 100_000  # ~3 soniyalik 16 kHz mono WAV


@dataclass
class RecognizedTrack:
    title: str
    artist: str
    album: str | None = None
    cover_url: str | None = None
    shazam_url: str | None = None

    @property
    def search_query(self) -> str:
        return f"{self.artist} - {self.title}".strip(" -")


def store_recognized_track(track: RecognizedTrack) -> str:
    now = time.monotonic()
    expired = [k for k, (ts, _) in _RECOGNIZED_CACHE.items() if now - ts > CACHE_TTL_SECONDS]
    for k in expired:
        _RECOGNIZED_CACHE.pop(k, None)

    token = uuid.uuid4().hex[:12]
    _RECOGNIZED_CACHE[token] = (now, track)
    return token


def get_recognized_track(token: str) -> RecognizedTrack | None:
    item = _RECOGNIZED_CACHE.get(token)
    if not item:
        return None
    ts, track = item
    if time.monotonic() - ts > CACHE_TTL_SECONDS:
        _RECOGNIZED_CACHE.pop(token, None)
        return None
    return track


def _extract_wav_16k_sync(media_path: Path, out_wav: Path, start: int = 0) -> None:
    cmd = [
        get_ffmpeg(),
        "-y",
        "-ss",
        str(start),
        "-i",
        str(media_path),
        "-vn",
        "-map",
        "0:a:0",
        "-t",
        "12",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "wav",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60)
    if proc.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size == 0:
        raise RuntimeError("Videodan audio ajratib bo'lmadi (ffmpeg xatosi).")


async def _recognize_with_shazam_free(wav_path: Path) -> RecognizedTrack | None:
    signature = (await Recognizer().recognize_path(str(wav_path))).signature

    url = (
        f"https://amp.shazam.com/discovery/v5/en/US/android/-/tag/"
        f"{uuid.uuid4()}/{uuid.uuid4()}"
        "?sync=true&webv3=true&sampling=true&connected=&shazamapiversion=v3"
        "&sharehub=true&video=v3"
    )
    body = {
        "geolocation": {"altitude": 300, "latitude": 41.3, "longitude": 69.2},
        "signature": {
            "samplems": signature.samples,
            "timestamp": int(time.time() * 1000),
            "uri": signature.uri,
        },
        "timestamp": int(time.time() * 1000),
        "timezone": "Asia/Tashkent",
    }
    headers = {
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 13; Pixel 7 Build/TQ3A.230901.001)",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    track_data = data.get("track")
    if not track_data:
        return None

    title = (track_data.get("title") or "").strip()
    artist = (track_data.get("subtitle") or "").strip()
    if not title:
        return None

    images = track_data.get("images") or {}
    cover_url = images.get("coverarthq") or images.get("coverart")
    album = None
    for section in track_data.get("sections", []):
        for meta in section.get("metadata", []):
            if meta.get("title") == "Album":
                album = meta.get("text")
                break

    return RecognizedTrack(
        title=title,
        artist=artist or "Noma'lum ijrochi",
        album=album,
        cover_url=cover_url,
        shazam_url=track_data.get("url"),
    )


async def _recognize_with_acrcloud(wav_path: Path) -> RecognizedTrack | None:
    audio_bytes = wav_path.read_bytes()
    host = settings.ACRCLOUD_HOST.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    access_key = settings.ACRCLOUD_ACCESS_KEY.strip()
    access_secret = settings.ACRCLOUD_ACCESS_SECRET.strip()

    timestamp = str(int(time.time()))
    string_to_sign = "\n".join(["POST", "/v1/identify", access_key, "audio", "1", timestamp])
    sign = base64.b64encode(
        hmac.new(access_secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"https://{host}/v1/identify",
            data={
                "access_key": access_key,
                "sample_bytes": str(len(audio_bytes)),
                "timestamp": timestamp,
                "signature": sign,
                "data_type": "audio",
                "signature_version": "1",
            },
            files={"sample": (wav_path.name, audio_bytes, "audio/wav")},
        )
        resp.raise_for_status()
        payload = resp.json()

    status_info = payload.get("status") or {}
    if status_info.get("code") == 1001:
        return None
    if status_info.get("code") != 0:
        raise RuntimeError(status_info.get("msg") or "ACRCloud xatosi")

    music_list = (payload.get("metadata") or {}).get("music") or []
    if not music_list:
        return None
    item = music_list[0]
    title = (item.get("title") or "").strip()
    artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name"))
    return RecognizedTrack(
        title=title,
        artist=artists or "Noma'lum ijrochi",
        album=(item.get("album") or {}).get("name"),
    )


async def _recognize_snippet(wav_path: Path) -> RecognizedTrack | None:
    """ACRCloud sozlangan bo'lsa avval u, topilmasa yoki xato bersa bepul Shazam."""
    if settings.ACRCLOUD_HOST and settings.ACRCLOUD_ACCESS_KEY and settings.ACRCLOUD_ACCESS_SECRET:
        try:
            track = await _recognize_with_acrcloud(wav_path)
            if track:
                return track
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning("ACRCloud xatosi, Shazam'ga o'tilmoqda: %s", exc)
    return await _recognize_with_shazam_free(wav_path)


async def recognize_song_from_media(media_path: Path) -> RecognizedTrack | None:
    """Qo'shiqni aniqlaydi: boshidan topilmasa, 15, 30 va 60-soniyadan ham urinadi."""
    with tempfile.TemporaryDirectory(prefix="tingla_shz_") as tmp_dir:
        for start in (0, 15, 30, 60):
            wav_path = Path(tmp_dir) / f"snippet_{start}.wav"
            try:
                await asyncio.to_thread(_extract_wav_16k_sync, media_path, wav_path, start)
                # Juda qisqa bo'lak (yozuv tugagan) bo'lsa to'xtaymiz
                if start and wav_path.stat().st_size < MIN_SNIPPET_BYTES:
                    break
                track = await _recognize_snippet(wav_path)
            except Exception:
                if start:
                    logger.warning("%s-soniyadagi bo'lak aniqlanmadi", start, exc_info=True)
                    break
                raise
            if track:
                return track
    return None
