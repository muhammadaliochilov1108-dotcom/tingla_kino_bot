from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import main_menu_kb
from app.bot.utils import ensure_user, safe_answer_callback

router = Router(name="fallback_router")


@router.message()
async def fallback_handler(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    user = await ensure_user(message.from_user)
    if await state.get_state() is not None:
        # Foydalanuvchi biror bo'lim ichida, lekin kutilmagan turdagi xabar yubordi
        await message.answer(
            "⚠️ Bu bosqichda bunday xabar qabul qilinmaydi. Ko'rsatmaga amal qiling yoki /cancel ni bosing."
        )
        return
    await message.answer(
        "🎵 Qo'shiq izlash uchun <b>🔍 Musiqa qidirish</b> tugmasini bosing yoki "
        "qo'shiq yangrayotgan video/audio yuboring! Kino uchun <b>🎬 Kino qidirish</b> ni bosing.",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )


@router.callback_query()
async def fallback_callback(callback: CallbackQuery) -> None:
    """Eskirgan yoki ruxsatsiz tugmalar — soat belgisi osilib qolmasligi uchun javob beramiz."""
    await safe_answer_callback(callback, "Bu tugma endi faol emas. /start ni bosing.")
