from aiogram import Router
from aiogram.types import Message

from app.bot.keyboards import main_menu_kb
from app.bot.utils import ensure_user

router = Router(name="fallback_router")


@router.message()
async def fallback_handler(message: Message) -> None:
    user = await ensure_user(message.from_user)
    await message.answer(
        "🎵 Qo'shiq izlash uchun <b>🔍 Musiqa qidirish</b> tugmasini bosing yoki "
        "qo'shiq yangrayotgan video/audio yuboring! Kino uchun <b>🎬 Kino qidirish</b> ni bosing.",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )
