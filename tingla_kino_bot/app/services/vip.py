"""VIP obuna, kunlik limit, to'lovlar va admin o'zgartiradigan sozlamalar."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.db.database import async_session
from app.db.models import BotSetting, DailyUsage, Payment, User

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=5))  # kunlik limit Toshkent vaqti bilan yangilanadi
PLANS = {30: "1 oy", 90: "3 oy", 365: "1 yil"}
DEFAULTS = {"free_limit": 10, "price_30": 100, "price_90": 250, "price_365": 800}

FREE_TTS_CHARS = 1500
VIP_TTS_CHARS = 4000  # Telegram bitta xabarda 4096 belgigacha beradi
VIP_PARALLEL_JOBS = 3


def utcnow() -> datetime:
    """SQLite vaqt mintaqasini saqlamaydi, shuning uchun hamma joyda mintaqasiz UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def fmt_date(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%d.%m.%Y")


def is_vip(user: User) -> bool:
    return user.is_admin or bool(user.vip_until and user.vip_until > utcnow())


# --- SOZLAMALAR ---
async def get_settings() -> dict[str, int]:
    async with async_session() as session:
        rows = (await session.scalars(select(BotSetting))).all()
    return DEFAULTS | {row.key: row.value for row in rows if row.key in DEFAULTS}


async def set_setting(key: str, value: int) -> None:
    async with async_session() as session:
        await session.merge(BotSetting(key=key, value=value))
        await session.commit()


# --- KUNLIK LIMIT ---
def today() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


async def downloads_left(user: User) -> int | None:
    """Bugun qolgan yuklashlar soni; None — cheklanmagan."""
    limit = (await get_settings())["free_limit"]
    if is_vip(user) or limit == 0:
        return None
    async with async_session() as session:
        used = await session.scalar(
            select(DailyUsage.count).where(DailyUsage.user_id == user.id, DailyUsage.day == today())
        )
    return max(0, limit - (used or 0))


async def count_download(user: User) -> None:
    day = today()
    bump = (
        update(DailyUsage)
        .where(DailyUsage.user_id == user.id, DailyUsage.day == day)
        .values(count=DailyUsage.count + 1)
    )
    async with async_session() as session:
        if not (await session.execute(bump)).rowcount:
            session.add(DailyUsage(user_id=user.id, day=day, count=1))
            try:
                await session.flush()
            except IntegrityError:  # parallel yuklash qatorni yaratib ulgurgan
                await session.rollback()
                await session.execute(bump)
        await session.commit()


# --- OBUNA ---
def _shift(user: User, days: int) -> None:
    now = utcnow()
    start = user.vip_until if user.vip_until and user.vip_until > now else now
    until = start + timedelta(days=days)
    user.vip_until = until if until > now else None
    user.vip_reminded = False


async def extend_vip(user_id: int, days: int) -> User | None:
    """Muddatni uzaytiradi: amaldagi obuna ustiga qo'shiladi."""
    async with async_session() as session:
        user = await session.get(User, user_id)
        if user:
            _shift(user, days)
            await session.commit()
        return user


async def remove_vip(user_id: int) -> User | None:
    async with async_session() as session:
        user = await session.get(User, user_id)
        if user:
            user.vip_until = None
            await session.commit()
        return user


async def record_payment(user_id: int, days: int, stars: int, charge_id: str) -> User | None:
    """To'lovni yozadi va VIP beradi. Telegram xabarni takror yuborsa None (ikki marta berilmaydi)."""
    async with async_session() as session:
        session.add(Payment(user_id=user_id, days=days, stars=stars, charge_id=charge_id))
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            return None
        user = await session.get_one(User, user_id)
        _shift(user, days)
        await session.commit()
        return user


async def mark_refunded(payment_id: int) -> None:
    async with async_session() as session:
        payment = await session.get_one(Payment, payment_id)
        if payment.refunded:
            return
        payment.refunded = True
        user = await session.get_one(User, payment.user_id)
        if user.vip_until:
            _shift(user, -payment.days)
        await session.commit()


# --- ESLATMA ---
async def remind_expiring(bot: Bot) -> None:
    now = utcnow()
    async with async_session() as session:
        users = (
            await session.scalars(
                select(User).where(
                    User.vip_until > now,
                    User.vip_until <= now + timedelta(days=1),
                    User.vip_reminded.is_(False),
                    User.is_banned.is_(False),
                )
            )
        ).all()
        for user in users:
            user.vip_reminded = True
        await session.commit()
    for user in users:
        try:
            await bot.send_message(
                user.telegram_id, "⏰ VIP obunangiz 24 soat ichida tugaydi. Uzaytirish uchun /vip ni bosing."
            )
        except TelegramAPIError as exc:
            logger.info("VIP eslatmasi yuborilmadi (%s): %s", user.telegram_id, exc)
        await asyncio.sleep(0.05)


async def reminder_loop(bot: Bot) -> None:
    while True:
        try:
            await remind_expiring(bot)
        except Exception:
            logger.exception("VIP eslatmalarida xatolik")
        await asyncio.sleep(3600)
