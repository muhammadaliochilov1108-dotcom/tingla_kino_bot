import html
import logging
import re
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db.database import async_session
from app.db.models import User

logger = logging.getLogger(__name__)

UPLOAD_TIMEOUT = 600  # katta fayl yuborishga standart 60 soniya yetmaydi
BUSY_TEXT = "⏳ Avvalgi so'rovingiz hali bajarilmoqda. Iltimos, tugashini kuting."

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BARE_URL_RE = re.compile(r"(?:[\w-]+\.)+[a-z]{2,}/\S+", re.IGNORECASE)
_active_users: Counter[int] = Counter()


def esc(value: str | None) -> str:
    return html.escape(value or "")


def fmt_duration(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m}:{s:02d}"


def extract_url(text: str | None) -> str | None:
    """Matndagi birinchi havola; "youtu.be/..." kabi sxemasiz yozilgani ham qabul qilinadi."""
    text = (text or "").strip()
    if match := _URL_RE.search(text):
        return match.group()
    return f"https://{text}" if _BARE_URL_RE.fullmatch(text) else None


@contextmanager
def user_job(user_id: int, limit: int = 1) -> Iterator[bool]:
    """Foydalanuvchining bir vaqtdagi og'ir vazifalarini cheklaydi: joy bo'lmasa False beradi."""
    if _active_users[user_id] >= limit:
        yield False
        return
    _active_users[user_id] += 1
    try:
        yield True
    finally:
        _active_users[user_id] -= 1
        if _active_users[user_id] <= 0:
            del _active_users[user_id]


async def ensure_user(tg_user) -> User:
    is_admin = tg_user.id in settings.admin_id_list
    by_telegram_id = select(User).where(User.telegram_id == tg_user.id)
    async with async_session() as session:
        user = await session.scalar(by_telegram_id)
        if user is None:
            user = User(telegram_id=tg_user.id, full_name=tg_user.full_name, username=tg_user.username, is_admin=is_admin)
            session.add(user)
            try:
                await session.commit()
                return user
            except IntegrityError:  # parallel kelgan xabar foydalanuvchini yaratib ulgurgan
                await session.rollback()
                user = (await session.scalars(by_telegram_id)).one()

        fresh = {"is_admin": is_admin, "full_name": tg_user.full_name, "username": tg_user.username}
        if any(getattr(user, key) != value for key, value in fresh.items()):
            for key, value in fresh.items():
                setattr(user, key, value)
            await session.commit()
        return user


async def safe_delete(message: Message) -> None:
    try:
        await message.delete()
    except TelegramAPIError as exc:
        logger.debug("delete xatosi: %s", exc)


async def safe_edit_text(message: Message, text: str) -> None:
    """Holat xabarini yangilaydi; tahrirlab bo'lmasa yangi xabar yuboradi."""
    try:
        await message.edit_text(text)
    except TelegramAPIError:
        await message.answer(text)


async def safe_edit_or_answer(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    try:
        # 48 soatdan eski xabar InaccessibleMessage bo'lib keladi va tahrirlanmaydi
        if isinstance(callback.message, Message):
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
