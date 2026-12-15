import asyncio
import logging
from datetime import timedelta

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, CallbackQuery
from sqlalchemy import update

from app.bot.handlers.admin import router as admin_router
from app.bot.handlers.admin_users import router as admin_users_router
from app.bot.handlers.common import router as common_router
from app.bot.handlers.errors import router as errors_router
from app.bot.handlers.fallback import router as fallback_router
from app.bot.handlers.playlists import router as playlists_router
from app.bot.handlers.user import router as user_router
from app.bot.handlers.vip import router as vip_router
from app.bot.keyboards import main_menu_kb
from app.bot.utils import ensure_user, safe_answer_callback
from app.config import settings
from app.db.database import async_session, engine, init_db
from app.db.seed import seed_database
from app.db.models import User
from app.kino import tmdb
from app.kino.handlers import router as kino_router
from app.services.vip import reminder_loop, utcnow

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # foydalanuvchi so'rovlari logga yozilmasin
logger = logging.getLogger(__name__)

COMMANDS = [
    BotCommand(command="start", description="Asosiy menyu"),
    BotCommand(command="help", description="Yordam"),
    BotCommand(command="vip", description="VIP obuna"),
    BotCommand(command="lang", description="Kino bo'limi tili"),
    BotCommand(command="paysupport", description="To'lov bo'yicha yordam"),
    BotCommand(command="cancel", description="Jarayonni bekor qilish"),
]
MENU_TEXTS = {b.text for row in main_menu_kb(True).keyboard for b in row}


SEEN_INTERVAL = timedelta(minutes=5)  # har bir xabarda bazaga yozmaslik uchun


async def track_user(handler, event, data):
    """Oxirgi faollikni yozadi va bloklangan foydalanuvchini to'xtatadi."""
    is_callback = isinstance(event, CallbackQuery)
    # To'lov xabari hech qachon tashlab yuborilmaydi
    if not event.from_user or not is_callback and (event.chat.type != "private" or event.successful_payment):
        return await handler(event, data)
    user = await ensure_user(event.from_user)
    if user.is_banned and not user.is_admin:
        if is_callback:
            await safe_answer_callback(event, "🚫 Siz botdan foydalana olmaysiz.", show_alert=True)
        return None
    now = utcnow()
    if not user.last_seen_at or now - user.last_seen_at > SEEN_INTERVAL:
        async with async_session() as session:
            await session.execute(update(User).where(User.id == user.id).values(last_seen_at=now))
            await session.commit()
    return await handler(event, data)


async def reset_on_menu(handler, event, data):
    """Menyu tugmasi yoki buyruq kelganda oldingi bo'lim holatini tozalaydi."""
    if event.text and (event.text in MENU_TEXTS or event.text.startswith("/")):
        await data["state"].clear()
        data["raw_state"] = None
    return await handler(event, data)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(track_user)
    dp.callback_query.outer_middleware(track_user)
    dp.message.outer_middleware(reset_on_menu)
    routers = (
        common_router, vip_router, admin_users_router, admin_router, user_router,
        playlists_router, kino_router, fallback_router, errors_router,
    )
    for r in routers:
        dp.include_router(r)
    return dp


async def main() -> None:
    await init_db()
    await seed_database()

    bot = Bot(token=settings.BOT_TOKEN)
    dp = build_dispatcher()

    reminders = asyncio.create_task(reminder_loop(bot))
    try:
        # Bot o'chiq turganda kelgan xabarlar ham javobsiz qolmaydi
        await bot.delete_webhook(drop_pending_updates=False)
        await bot.set_my_commands(COMMANDS)
        logger.info("%s bot ishga tushmoqda...", settings.APP_NAME)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            tmdb.session = session
            await dp.start_polling(bot)
    finally:
        reminders.cancel()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
