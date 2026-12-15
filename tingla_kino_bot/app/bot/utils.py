import html
import logging
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup
from sqlalchemy import select

from app.config import settings
from app.db.database import async_session
from app.db.models import User

logger = logging.getLogger(__name__)


def esc(value: str | None) -> str:
    return html.escape(value or "")


def fmt_duration(sec: int | None) -> str:
    m, s = divmod(max(0, int(sec or 0)), 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def cb_ints(data: str | None, count: int = 1) -> list[int] | None:
    """`prefix:1:2` ko'rinishidagi callback_data'dan butun sonlarni xavfsiz ajratadi."""
    parts = (data or "").split(":")[1:]
    if len(parts) != count:
        return None
    try:
        return [int(p) for p in parts]
    except ValueError:
        return None


def like_pattern(query: str) -> str:
    """LIKE so'rovi uchun maxsus belgilarni ekranlaydi (escape='\\')."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def ensure_user(tg_user) -> User:
    async with async_session() as session:
        user = await session.scalar(select(User).where(User.telegram_id == tg_user.id))
        is_admin = tg_user.id in settings.admin_id_list
        if user is None:
            user = User(
                telegram_id=tg_user.id,
                full_name=tg_user.full_name,
                username=tg_user.username,
                is_admin=is_admin,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
        elif (
            user.is_admin != is_admin
            or user.full_name != tg_user.full_name
            or user.username != tg_user.username
        ):
            user.is_admin = is_admin
            user.full_name = tg_user.full_name
            user.username = tg_user.username
            await session.commit()
        return user


async def safe_edit_or_answer(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    try:
        if callback.message:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=reply_markup)
            return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
    except TelegramAPIError as exc:
        logger.warning("edit_text xatosi: %s", exc)

    try:
        if callback.message:
            await callback.message.answer(text, parse_mode="HTML", reply_markup=reply_markup)
    except TelegramAPIError as exc:
        logger.error("answer xatosi: %s", exc)


async def safe_answer_callback(callback: CallbackQuery, text: str | None = None, show_alert: bool = False) -> None:
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramAPIError as exc:
        logger.debug("callback.answer xatosi: %s", exc)
