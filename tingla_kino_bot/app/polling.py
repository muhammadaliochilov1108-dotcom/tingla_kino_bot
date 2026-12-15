import asyncio
import logging

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from app.bot.handlers.admin import router as admin_router
from app.bot.handlers.common import router as common_router
from app.bot.handlers.errors import router as errors_router
from app.bot.handlers.fallback import router as fallback_router
from app.bot.handlers.playlists import router as playlists_router
from app.bot.handlers.user import router as user_router
from app.bot.keyboards import main_menu_kb
from app.config import settings
from app.db.database import engine, init_db
from app.db.seed import seed_database
from app.kino import tmdb
from app.kino.handlers import router as kino_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # foydalanuvchi so'rovlari logga yozilmasin
logger = logging.getLogger(__name__)

COMMANDS = [
    BotCommand(command="start", description="Asosiy menyu"),
    BotCommand(command="help", description="Yordam"),
    BotCommand(command="lang", description="Kino bo'limi tili"),
    BotCommand(command="cancel", description="Jarayonni bekor qilish"),
]
MENU_TEXTS = {b.text for row in main_menu_kb(True).keyboard for b in row}


async def reset_on_menu(handler, event, data):
    """Menyu tugmasi yoki buyruq kelganda oldingi bo'lim holatini tozalaydi."""
    if event.text and (event.text in MENU_TEXTS or event.text.startswith("/")):
        await data["state"].clear()
        data["raw_state"] = None
    return await handler(event, data)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(reset_on_menu)
    for r in (common_router, admin_router, user_router, playlists_router, kino_router, fallback_router, errors_router):
        dp.include_router(r)
    return dp


async def main() -> None:
    await init_db()
    await seed_database()

    bot = Bot(token=settings.BOT_TOKEN)
    dp = build_dispatcher()

    try:
        # Bot o'chiq turganda kelgan xabarlar ham javobsiz qolmaydi
        await bot.delete_webhook(drop_pending_updates=False)
        await bot.set_my_commands(COMMANDS)
        logger.info("%s bot ishga tushmoqda...", settings.APP_NAME)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            tmdb.session = session
            await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
