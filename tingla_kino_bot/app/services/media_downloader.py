import asyncio
import ipaddress
import logging
import shutil
import socket
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx
import yt_dlp

from app.services.ffmpeg import get_ffmpeg

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 45 * 1024 * 1024  # 45 MB (Telegram Bot API 50 MB chegarasi)
MAX_SOURCE_BYTES = 150 * 1024 * 1024  # MP3 ga siqishdan oldingi asl fayl chegarasi
MAX_REDIRECTS = 5
AUDIO_BITRATES = (192, 128, 96, 64)
AUDIO_FORMAT = "bestaudio[ext=m4a]/bestaudio/best"
VIDEO_FORMAT = "/".join(
    [
        f"bv*[height<={h}][ext=mp4][vcodec^=avc1][filesize_approx<{mb}M]+ba[ext=m4a][filesize_approx<8M]"
        for h, mb in ((720, 35), (480, 35), (360, 35), (240, 35))
    ]
    + ["best[ext=mp4][filesize_approx<45M]", "best[ext=mp4][height<=720]", "best[height<=720]", "best"]
)

# Bir vaqtdagi yuklashlar; VIP navbati alohida, oddiy foydalanuvchilar uni band qila olmaydi
_free_slots = asyncio.Semaphore(2)
_vip_slots = asyncio.Semaphore(3)


class DownloadError(RuntimeError):
    """Matni foydalanuvchiga ko'rsatish uchun tayyor bo'lgan xato."""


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
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Faqat http:// yoki https:// havolalar qabul qilinadi.")

    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("Ichki tarmoq manzillaridan yuklash taqiqlangan.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return cleaned  # IP emas, oddiy domen
    if not ip.is_global:
        raise ValueError("Ichki IP manzillardan yuklash taqiqlangan.")
    return cleaned


def _check_resolved_host(url: str) -> None:
    """Domen ichki tarmoq IP'siga ishora qilsa rad etadi."""
    try:
        infos = socket.getaddrinfo(urlparse(url).hostname, None)
    except (socket.gaierror, UnicodeError) as exc:
        raise DownloadError("Havoladagi sayt topilmadi.") from exc
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("Ichki tarmoq manzillaridan yuklash taqiqlangan.")


def pick_audio_bitrate(duration_sec: float) -> int:
    """Fayl Telegram chegarasiga sig'adigan eng yuqori MP3 sifatini tanlaydi."""
    for kbps in AUDIO_BITRATES:
        if duration_sec * kbps * 1000 / 8 <= MAX_FILE_BYTES * 0.97:
            return kbps
    raise DownloadError("Audio juda uzun (taxminan 1,5 soatgacha bo'lganini yuklash mumkin).")


def _explain(exc: Exception) -> str:
    text = str(exc).lower()
    if "private" in text or "login" in text or "cookies" in text or "sign in" in text:
        return "Bu media yopiq yoki akkauntga kirishni talab qiladi."
    if "unsupported url" in text or "no suitable extractor" in text:
        return "Bu havola qo'llab-quvvatlanmaydi."
    if "unavailable" in text or "not available" in text or "404" in text:
        return "Media o'chirilgan yoki hududda mavjud emas."
    return "Yuklab bo'lmadi. Havolani tekshirib, birozdan keyin qayta urinib ko'ring."


def _has_site_extractor(url: str) -> bool:
    return any(
        ie.suitable(url) for ie in yt_dlp.extractor.gen_extractor_classes() if ie.IE_NAME != "generic"
    )


def _ydl_download_sync(target: str, media_type: str, temp_dir: Path) -> DownloadedAudio:
    is_video = media_type == "video"
    ydl_opts = {
        "format": VIDEO_FORMAT if is_video else AUDIO_FORMAT,
        "outtmpl": str(temp_dir / "%(id).80B.%(ext)s"),
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 3,
        "max_filesize": MAX_FILE_BYTES if is_video else MAX_SOURCE_BYTES,
        "ffmpeg_location": get_ffmpeg(),
        # "generic" ixtiyoriy manzilga (jumladan ichki tarmoqqa) so'rov yuborishi mumkin
        "allowed_extractors": ["default", "-generic"],
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if is_video:
        ydl_opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target, download=False) or {}
        if "entries" in info:
            info = next((e for e in info["entries"] or [] if e), None)
        if not info:
            raise DownloadError("Hech narsa topilmadi.")
        if info.get("is_live"):
            raise DownloadError("Jonli efirni yuklab bo'lmaydi.")

        duration = int(info.get("duration") or 0)
        if not is_video:
            ydl_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": str(pick_audio_bitrate(duration)),
                }
            ]
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.process_ie_result(info, download=True)
    except yt_dlp.utils.YoutubeDLError as exc:
        logger.warning("yt-dlp xatosi: %s", exc)
        raise DownloadError(_explain(exc)) from exc

    files = [p for p in temp_dir.iterdir() if p.is_file() and p.suffix != ".part"]
    if not files:
        raise DownloadError("Fayl hajmi juda katta (45 MB gacha yuklash mumkin).")
    file_path = max(files, key=lambda p: p.stat().st_size)
    if file_path.stat().st_size > MAX_FILE_BYTES:
        raise DownloadError("Fayl hajmi 45 MB dan katta.")

    return DownloadedAudio(
        file_path=file_path,
        temp_dir=temp_dir,
        title=(info.get("title") or "Yuklangan trek")[:140],
        artist=(info.get("artist") or info.get("uploader") or "Tingla Music")[:140],
        duration_sec=duration,
        webpage_url=info.get("webpage_url"),
    )


async def _direct_download(url: str, temp_dir: Path) -> DownloadedAudio:
    """To'g'ridan-to'g'ri audio havola; har bir redirect manzili alohida tekshiriladi."""
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                validate_public_url(url)
                await asyncio.to_thread(_check_resolved_host, url)
                async with client.stream("GET", url) as resp:
                    if resp.is_redirect:
                        url = urljoin(url, resp.headers["location"])
                        continue
                    resp.raise_for_status()
                    content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    name = Path(unquote(urlparse(url).path)).name or "audio"
                    suffix = Path(name).suffix.lower()
                    if not content_type.startswith("audio/") and not (
                        content_type in {"application/octet-stream", "binary/octet-stream", ""}
                        and suffix in {".mp3", ".m4a", ".ogg", ".wav", ".flac", ".aac", ".opus"}
                    ):
                        raise DownloadError("Bu havolada audio topilmadi.")
                    file_path = temp_dir / f"audio{suffix if suffix[1:].isalnum() else '.mp3'}"
                    size = 0
                    with file_path.open("wb") as out:
                        async for chunk in resp.aiter_bytes(1 << 16):
                            size += len(chunk)
                            if size > MAX_FILE_BYTES:
                                raise DownloadError("Fayl hajmi 45 MB dan katta.")
                            out.write(chunk)
                    return DownloadedAudio(
                        file_path=file_path,
                        temp_dir=temp_dir,
                        title=(Path(name).stem or "Yuklangan trek")[:140],
                        artist=(urlparse(url).hostname or "Tingla Music")[:140],
                        duration_sec=0,
                        webpage_url=url,
                    )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        logger.warning("Havoladan yuklash xatosi: %s", exc)
        raise DownloadError("Havola ochilmadi. Manzilni tekshirib qayta yuboring.") from exc
    raise DownloadError("Havola juda ko'p marta boshqa manzilga yo'naltirildi.")


def _new_temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="tingla_dl_"))


async def download_from_url(url: str, media_type: str = "audio", vip: bool = False) -> DownloadedAudio:
    try:
        validated = validate_public_url(url)
        async with _vip_slots if vip else _free_slots:
            temp_dir = _new_temp_dir()
            try:
                if await asyncio.to_thread(_has_site_extractor, validated):
                    return await asyncio.to_thread(_ydl_download_sync, validated, media_type, temp_dir)
                if media_type == "video":
                    raise DownloadError("Bu saytdan video yuklab bo'lmaydi, MP3 ni sinab ko'ring.")
                return await _direct_download(validated, temp_dir)
            except BaseException:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise
    except ValueError as exc:
        raise DownloadError(str(exc)) from exc


async def search_and_download_youtube(
    query: str, media_type: str = "audio", vip: bool = False
) -> DownloadedAudio:
    """YouTube'dan qo'shiq nomi bo'yicha birinchi natijani audio (MP3) yoki video (MP4) qilib yuklaydi."""
    suffix = "official video" if media_type == "video" else "audio"
    async with _vip_slots if vip else _free_slots:
        temp_dir = _new_temp_dir()
        try:
            return await asyncio.to_thread(
                _ydl_download_sync, f"ytsearch1:{query} {suffix}", media_type, temp_dir
            )
        except BaseException:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
