import asyncio
import logging

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.handlers.admin import router as admin_router
from app.bot.handlers.common import router as common_router
from app.bot.handlers.errors import router as errors_router
from app.bot.handlers.fallback import router as fallback_router
from app.bot.handlers.user import router as user_router
from app.bot.keyboards import main_menu_kb
from app.config import settings
from app.db.database import init_db
from app.db.seed import seed_database
from app.kino import tmdb
from app.kino.handlers import router as kino_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def reset_on_menu(handler, event, data):
    """Menyu tugmasi bosilganda oldingi bo'lim holatini tozalaydi."""
    menu = {b.text for row in main_menu_kb(True).keyboard for b in row}
    if event.text in menu:
        await data["state"].clear()
        data["raw_state"] = None
    return await handler(event, data)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(reset_on_menu)
    for r in (common_router, admin_router, user_router, kino_router, fallback_router, errors_router):
        dp.include_router(r)
    return dp


async def main() -> None:
    await init_db()
    await seed_database()

    bot = Bot(token=settings.BOT_TOKEN)
    dp = build_dispatcher()

    await bot.delete_webhook(drop_pending_updates=True)
    logger.info("Tingla Music bot ishga tushmoqda...")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            tmdb.session = session
            await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
