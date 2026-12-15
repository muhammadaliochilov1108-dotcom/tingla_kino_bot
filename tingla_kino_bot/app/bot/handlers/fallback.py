from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app.bot.handlers.user import MAX_QUERY_CHARS, run_download, run_search
from app.bot.keyboards import main_menu_kb
from app.bot.utils import ensure_user, extract_url, safe_answer_callback

router = Router(name="fallback_router")


@router.message(F.chat.type == "private")
async def fallback_handler(message: Message) -> None:
    """Tugma bosilmagan xabar: havola bo'lsa yuklaydi, oddiy matn bo'lsa musiqa qidiradi."""
    text = (message.text or "").strip()
    if not text.startswith("/"):
        if url := extract_url(text):
            await run_download(message, url)
            return
        if 2 <= len(text) <= MAX_QUERY_CHARS:
            await run_search(message)
            return

    user = await ensure_user(message.from_user)
    await message.answer(
        "🎵 Qo'shiq nomini yozing, havola tashlang yoki qo'shiq yangrayotgan video/audio yuboring.\n"
        "Kino uchun <b>🎬 Kino qidirish</b> ni bosing. Batafsil: /help",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )


@router.callback_query()
async def stale_callback(callback: CallbackQuery) -> None:
    """Eskirgan tugma: javob berilmasa Telegram'da yuklanish belgisi aylanib qoladi."""
    await safe_answer_callback(callback, "Bu tugma eskirgan. Menyudan qaytadan tanlang.", show_alert=True)
