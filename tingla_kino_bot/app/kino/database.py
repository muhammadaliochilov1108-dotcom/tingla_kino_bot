"""Kino bo'limi tili: asosiy ma'lumotlar bazasidagi `user_settings` jadvalida saqlanadi."""
import logging
import sqlite3
from pathlib import Path

from sqlalchemy import select

from app.db.database import async_session
from app.db.models import UserSetting

logger = logging.getLogger(__name__)

LEGACY_DB = Path(__file__).resolve().parents[2] / "kino_users.db"
_cache: dict[int, str | None] = {}


async def get_lang(user_id: int) -> str | None:
    if user_id in _cache:
        return _cache[user_id]
    async with async_session() as session:
        lang = await session.scalar(select(UserSetting.kino_lang).where(UserSetting.telegram_id == user_id))
    _cache[user_id] = lang
    return lang


async def set_lang(user_id: int, lang: str) -> None:
    async with async_session() as session:
        row = await session.get(UserSetting, user_id)
        if row is None:
            session.add(UserSetting(telegram_id=user_id, kino_lang=lang))
        else:
            row.kino_lang = lang
        await session.commit()
    _cache[user_id] = lang


async def import_legacy_langs() -> None:
    """Eski `kino_users.db` faylidagi tillarni bir marta asosiy bazaga ko'chiradi."""
    if not LEGACY_DB.is_file():
        return
    try:
        with sqlite3.connect(LEGACY_DB) as db:
            rows = db.execute("SELECT id, lang FROM users").fetchall()
    except sqlite3.Error:
        logger.warning("kino_users.db o'qilmadi", exc_info=True)
        return

    async with async_session() as session:
        for user_id, lang in rows:
            if lang and await session.get(UserSetting, user_id) is None:
                session.add(UserSetting(telegram_id=user_id, kino_lang=lang))
        await session.commit()
    LEGACY_DB.rename(LEGACY_DB.with_suffix(".db.migrated"))
    logger.info("kino_users.db dan %s ta foydalanuvchi tili ko'chirildi", len(rows))
