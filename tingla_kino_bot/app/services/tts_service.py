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


async def synthesize_speech(text: str, voice: str = "uz-UZ-MadinaNeural") -> Path:
    """Matnni edge-tts orqali MP3 ovozli faylga aylantiradi."""
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Matn bo'sh bo'lmasligi kerak.")
    if len(cleaned) > 1500:
        raise ValueError("Matn uzunligi 1500 ta belgidan oshmasligi kerak.")
    if voice not in SUPPORTED_VOICES:
        voice = "uz-UZ-MadinaNeural"

    out_dir = Path(tempfile.gettempdir()) / "tingla_tts"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{uuid.uuid4().hex}.mp3"

    communicate = edge_tts.Communicate(cleaned, voice)
    await communicate.save(str(out_path))
    return out_path
