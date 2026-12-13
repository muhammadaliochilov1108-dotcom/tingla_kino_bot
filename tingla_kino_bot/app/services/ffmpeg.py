import shutil

import imageio_ffmpeg


def get_ffmpeg() -> str:
    """Tizimdagi ffmpeg, bo'lmasa pip orqali kelgan nusxasi."""
    return shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
