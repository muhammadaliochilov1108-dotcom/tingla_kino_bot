import tempfile
import uuid
from pathlib import Path

import edge_tts

SUPPORTED_VOICES = {
    "uz-UZ-MadinaNeural": "🇺🇿 Madina (O'zbek)",
    "uz-UZ-SardorNeural": "🇺🇿 Sardor (O'zbek)",
    "ru-RU-SvetlanaNeural": "🇷🇺 Svetlana (Rus)",
    "en-US-AriaNeural": "🇺🇸 Aria (Ingliz)",
}
MAX_TTS_CHARS = 1500


async def synthesize_speech(text: str, voice: str = "uz-UZ-MadinaNeural") -> Path:
    """Matnni edge-tts orqali MP3 ovozli faylga aylantiradi."""
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Matn bo'sh bo'lmasligi kerak.")
    if len(cleaned) > MAX_TTS_CHARS:
        raise ValueError(f"Matn uzunligi {MAX_TTS_CHARS} ta belgidan oshmasligi kerak.")
    if voice not in SUPPORTED_VOICES:
        voice = "uz-UZ-MadinaNeural"

    out_dir = Path(tempfile.gettempdir()) / "tingla_tts"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{uuid.uuid4().hex}.mp3"

    communicate = edge_tts.Communicate(cleaned, voice)
    try:
        await communicate.save(str(out_path))
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    if not out_path.is_file() or out_path.stat().st_size == 0:
        out_path.unlink(missing_ok=True)
        raise RuntimeError("TTS xizmati bo'sh javob qaytardi.")
    return out_path
