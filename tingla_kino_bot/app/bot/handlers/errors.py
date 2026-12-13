import logging
from aiogram import Router
from aiogram.types import ErrorEvent

logger = logging.getLogger(__name__)
router = Router(name="errors_router")


@router.error()
async def global_error_handler(event: ErrorEvent) -> None:
    logger.exception("Bot xatosi: %s", event.exception)
    update = event.update
    try:
        if update.message:
            await update.message.answer("⚠️ Texnik xatolik yuz berdi. Iltimos, /start ni bosing.")
        elif update.callback_query:
            await update.callback_query.answer("⚠️ Texnik xatolik yuz berdi.", show_alert=True)
    except Exception:
        pass
