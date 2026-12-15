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

from app.config import settings
from app.services.ffmpeg import get_ffmpeg
from app.services.shazam_fingerprint import build_shazam_signature, read_wav_mono_16k

try:  # Rasmiy Shazam imzo algoritmi (Rust) — eng aniq natija beradi
    from shazamio import Shazam
except ImportError:  # pragma: no cover - kutubxona o'rnatilmagan bo'lsa
    Shazam = None

logger = logging.getLogger(__name__)

_RECOGNIZED_CACHE: dict[str, tuple[float, "RecognizedTrack"]] = {}
CACHE_TTL_SECONDS = 3600  # 1 soat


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
    samples = await asyncio.to_thread(read_wav_mono_16k, str(wav_path))
    uri, sample_ms = await asyncio.to_thread(build_shazam_signature, samples)

    url = (
        f"https://amp.shazam.com/discovery/v5/en/US/android/-/tag/"
        f"{uuid.uuid4()}/{uuid.uuid4()}"
        "?sync=true&webv3=true&sampling=true&connected=&shazamapiversion=v3"
        "&sharehub=true&video=v3"
    )
    body = {
        "geolocation": {"altitude": 300, "latitude": 41.3, "longitude": 69.2},
        "signature": {"samplems": sample_ms, "timestamp": int(time.time() * 1000), "uri": uri},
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

    return _track_from_shazam_payload(data)


def _track_from_shazam_payload(data: dict) -> RecognizedTrack | None:
    track_data = data.get("track")
    if not track_data:
        return None
    title = (track_data.get("title") or "").strip()
    if not title:
        return None
    images = track_data.get("images") or {}
    album = None
    for section in track_data.get("sections", []):
        for meta in section.get("metadata", []):
            if meta.get("title") == "Album":
                album = meta.get("text")
                break
    return RecognizedTrack(
        title=title,
        artist=(track_data.get("subtitle") or "").strip() or "Noma'lum ijrochi",
        album=album,
        cover_url=images.get("coverarthq") or images.get("coverart"),
        shazam_url=track_data.get("url"),
    )


async def _recognize_with_shazamio(wav_path: Path) -> RecognizedTrack | None:
    data = await Shazam().recognize(str(wav_path))
    return _track_from_shazam_payload(data or {})


async def _recognize_with_audd(wav_path: Path) -> RecognizedTrack | None:
    audio_bytes = await asyncio.to_thread(wav_path.read_bytes)
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.audd.io/",
            data={"api_token": settings.AUDD_API_TOKEN.strip(), "return": "spotify,deezer"},
            files={"file": (wav_path.name, audio_bytes, "audio/wav")},
        )
        resp.raise_for_status()
        payload = resp.json()
    if payload.get("status") != "success":
        raise RuntimeError(str((payload.get("error") or {}).get("error_message") or "AudD xatosi"))
    result = payload.get("result")
    if not result or not result.get("title"):
        return None
    cover = None
    spotify = result.get("spotify") or {}
    images = (spotify.get("album") or {}).get("images") or []
    if images:
        cover = images[0].get("url")
    elif (result.get("deezer") or {}).get("album"):
        cover = result["deezer"]["album"].get("cover_xl")
    return RecognizedTrack(
        title=result["title"].strip(),
        artist=(result.get("artist") or "").strip() or "Noma'lum ijrochi",
        album=result.get("album"),
        cover_url=cover,
        shazam_url=result.get("song_link"),
    )


async def _recognize_with_acrcloud(wav_path: Path) -> RecognizedTrack | None:
    audio_bytes = await asyncio.to_thread(wav_path.read_bytes)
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


def _recognizers():
    """Mavjud aniqlash xizmatlari ro'yxati (ustuvorlik tartibida)."""
    chain = []
    if settings.ACRCLOUD_HOST and settings.ACRCLOUD_ACCESS_KEY and settings.ACRCLOUD_ACCESS_SECRET:
        chain.append(("acrcloud", _recognize_with_acrcloud))
    chain.append(("shazam", _recognize_with_shazamio if Shazam is not None else _recognize_with_shazam_free))
    if settings.AUDD_API_TOKEN.strip():
        chain.append(("audd", _recognize_with_audd))
    return chain


async def _recognize_snippet(wav_path: Path) -> RecognizedTrack | None:
    errors = []
    for name, recognize in _recognizers():
        try:
            track = await recognize(wav_path)
        except Exception as exc:  # bitta xizmat ishlamasa keyingisiga o'tamiz
            logger.warning("%s orqali aniqlashda xatolik: %s", name, exc)
            errors.append(exc)
            continue
        if track:
            logger.info("Qo'shiq %s orqali aniqlandi: %s", name, track.search_query)
            return track
    if errors and len(errors) == len(_recognizers()):
        raise RuntimeError("Barcha aniqlash xizmatlari ishlamadi") from errors[-1]
    return None


async def recognize_song_from_media(media_path: Path) -> RecognizedTrack | None:
    """Qo'shiqni aniqlaydi: boshidan topilmasa, 15 va 30-soniyadan ham urinadi."""
    with tempfile.TemporaryDirectory(prefix="tingla_shz_") as tmp_dir:
        for start in (0, 15, 30):
            wav_path = Path(tmp_dir) / f"snippet_{start}.wav"
            try:
                await asyncio.to_thread(_extract_wav_16k_sync, media_path, wav_path, start)
            except Exception:
                if start:
                    break  # fayl shu nuqtagacha davom etmaydi
                raise
            # Juda qisqa bo'lak (yozuv tugagan) bo'lsa to'xtaymiz (~3 soniyadan kam)
            if start and wav_path.stat().st_size < 100_000:
                break
            track = await _recognize_snippet(wav_path)
            if track:
                return track
    return None
