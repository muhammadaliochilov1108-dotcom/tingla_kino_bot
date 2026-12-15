from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]
SQLITE_PREFIX = "sqlite+aiosqlite:///"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8-sig",
        extra="ignore",
    )

    BOT_TOKEN: str
    ADMIN_IDS: str = ""
    DATABASE_URL: str = "sqlite+aiosqlite:///./tingla_music.db"
    AUTO_INIT_DB: bool = True

    # Musiqa aniqlash: ACRCloud ixtiyoriy, bo'sh bo'lsa bepul Shazam ishlatiladi
    ACRCLOUD_HOST: str = ""
    ACRCLOUD_ACCESS_KEY: str = ""
    ACRCLOUD_ACCESS_SECRET: str = ""

    # Kino bo'limi (themoviedb.org -> Settings -> API)
    TMDB_API_KEY: str = ""
    REGION: str = "UZ"

    # Loyiha nomi
    APP_NAME: str = "Tingla Music"

    @field_validator("DATABASE_URL")
    @classmethod
    def _absolute_sqlite_path(cls, value: str) -> str:
        """Nisbiy SQLite yo'lini loyiha papkasiga bog'laydi (qayerdan ishga tushirilsa ham bitta baza)."""
        path = value.removeprefix(SQLITE_PREFIX)
        if path == value or not path or path.startswith(":memory:") or Path(path).is_absolute():
            return value
        return f"{SQLITE_PREFIX}{(BASE_DIR / path).as_posix()}"

    @property
    def admin_id_list(self) -> list[int]:
        if not self.ADMIN_IDS.strip():
            return []
        return [int(x.strip()) for x in self.ADMIN_IDS.split(",") if x.strip().isdigit()]


settings = Settings()
