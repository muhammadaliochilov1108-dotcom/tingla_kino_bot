from collections.abc import AsyncGenerator
from sqlalchemy import event, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

_APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ‘’`´", "'"))


def norm_text(value: str | None) -> str:
    """Qidiruv uchun: kirillchada ham katta-kichik harfni, o'/g' dagi turli tutuq belgilarini tenglashtiradi."""
    return (value or "").translate(_APOSTROPHES).lower()


is_sqlite = settings.DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_pre_ping=not is_sqlite,
    connect_args=connect_args,
)

if is_sqlite:
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        dbapi_connection.create_function("norm_text", 1, norm_text)
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


# create_all mavjud jadvalga ustun qo'shmaydi, eski bazalar uchun o'zimiz qo'shamiz
USER_COLUMNS = {
    "vip_until": "DATETIME",
    "vip_reminded": "BOOLEAN NOT NULL DEFAULT 0",
    "is_banned": "BOOLEAN NOT NULL DEFAULT 0",
    "last_seen_at": "DATETIME",
}


def _add_missing_columns(conn) -> None:
    existing = {column["name"] for column in inspect(conn).get_columns("users")}
    for name, ddl in USER_COLUMNS.items():
        if name not in existing:
            conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))


async def init_db() -> None:
    from app.db import models  # noqa: F401

    if not settings.AUTO_INIT_DB:
        return

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if is_sqlite:
            await conn.run_sync(_add_missing_columns)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session() as session:
        yield session
