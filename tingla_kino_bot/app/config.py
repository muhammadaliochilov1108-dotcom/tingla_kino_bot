from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    BOT_TOKEN: str
    ADMIN_IDS: str = ""
    DATABASE_URL: str = "sqlite+aiosqlite:///./tingla_music.db"
    AUTO_INIT_DB: bool = True

    # Musiqa aniqlash (1-variant: ACRCloud bepul API, 2-variant: AudD API)
    ACRCLOUD_HOST: str = ""
    ACRCLOUD_ACCESS_KEY: str = ""
    ACRCLOUD_ACCESS_SECRET: str = ""
    AUDD_API_TOKEN: str = "test"

    # Kino bo'limi (themoviedb.org -> Settings -> API)
    TMDB_API_KEY: str = ""
    REGION: str = "UZ"

    # Loyiha nomi
    APP_NAME: str = "Tingla Music"

    @property
    def admin_id_list(self) -> list[int]:
        if not self.ADMIN_IDS.strip():
            return []
        return [int(x.strip()) for x in self.ADMIN_IDS.split(",") if x.strip().isdigit()]


settings = Settings()
