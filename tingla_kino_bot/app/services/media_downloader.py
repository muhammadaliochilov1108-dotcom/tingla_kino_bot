import asyncio
import ipaddress
import logging
import shutil
import socket
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

from app.services.ffmpeg import get_ffmpeg

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 45 * 1024 * 1024  # 45 MB (Telegram Bot API 50 MB chegarasi)


@dataclass
class DownloadedAudio:
    file_path: Path
    temp_dir: Path
    title: str
    artist: str
    duration_sec: int
    webpage_url: str | None = None

    def cleanup(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)


def validate_public_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Faqat http:// yoki https:// havolalar qabul qilinadi.")

    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        raise ValueError("Ichki tarmoq manzillaridan yuklash taqiqlangan.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("Ichki IP manzillardan yuklash taqiqlangan.")
    except ValueError as exc:
        if "taqiqlangan" in str(exc):
            raise
    return cleaned


def _ydl_download_sync(target: str, media_type: str = "audio") -> DownloadedAudio:
    temp_dir = Path(tempfile.gettempdir()) / f"tingla_dl_{uuid.uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    out_tmpl = str(temp_dir / "%(id)s.%(ext)s")
    ffmpeg = get_ffmpeg()

    if media_type == "video":
        ydl_opts = {
            "format": "best[ext=mp4][filesize<45M]/best[ext=mp4]/best",
            "outtmpl": out_tmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "max_filesize": MAX_FILE_BYTES,
        }
        if ffmpeg:
            ydl_opts["format"] = "best[ext=mp4][filesize<45M]/bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            ydl_opts["merge_output_format"] = "mp4"
    else:
        ydl_opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": out_tmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "max_filesize": MAX_FILE_BYTES,
        }
        if ffmpeg:
            ydl_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]

    ydl_opts["ffmpeg_location"] = ffmpeg

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target, download=True)
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError(f"Media yuklab bo'lmadi: {exc}") from exc

    if info and "entries" in info and info["entries"]:
        info = info["entries"][0]

    files = [p for p in temp_dir.iterdir() if p.is_file()]
    if not files:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError("Fayl topilmadi (hajmi 45 MB dan katta bo'lishi mumkin).")

    file_path = max(files, key=lambda p: p.stat().st_size)
    if file_path.stat().st_size > MAX_FILE_BYTES:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError("Fayl hajmi 45 MB dan oshib ketdi.")

    title = ((info or {}).get("title") or "Yuklangan trek")[:140]
    artist = ((info or {}).get("artist") or (info or {}).get("uploader") or "Tingla Music")[:140]
    duration = int((info or {}).get("duration") or 0)
    webpage_url = (info or {}).get("webpage_url")

    return DownloadedAudio(
        file_path=file_path,
        temp_dir=temp_dir,
        title=title,
        artist=artist,
        duration_sec=duration,
        webpage_url=webpage_url,
    )


_downloads = asyncio.Semaphore(2)  # bir vaqtda ko'pi bilan 2 ta yuklash


def _check_resolved_host(url: str) -> None:
    """Domen ichki tarmoq IP'siga ishora qilsa rad etadi."""
    try:
        infos = socket.getaddrinfo(urlparse(url).hostname, None)
    except socket.gaierror:
        return
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("Ichki tarmoq manzillaridan yuklash taqiqlangan.")


async def download_audio_from_url(url: str) -> DownloadedAudio:
    validated = validate_public_url(url)
    await asyncio.to_thread(_check_resolved_host, validated)
    async with _downloads:
        return await asyncio.to_thread(_ydl_download_sync, validated, "audio")


async def search_and_download_youtube(query: str, media_type: str = "audio") -> DownloadedAudio:
    """YouTube'dan qo'shiq nomi bo'yicha birinchi natijani audio (MP3/M4A) yoki video (MP4) qilib yuklaydi."""
    suffix = "official video" if media_type == "video" else "audio"
    search_target = f"ytsearch1:{query} {suffix}"
    async with _downloads:
        return await asyncio.to_thread(_ydl_download_sync, search_target, media_type)
