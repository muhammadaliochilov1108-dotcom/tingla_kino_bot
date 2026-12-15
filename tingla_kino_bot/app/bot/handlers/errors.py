import logging

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ErrorEvent

logger = logging.getLogger(__name__)
router = Router(name="errors_router")


@router.error()
async def global_error_handler(event: ErrorEvent) -> bool:
    exc = event.exception
    if isinstance(exc, TelegramBadRequest) and "message is not modified" in str(exc).lower():
        return True
    if isinstance(exc, TelegramForbiddenError):  # foydalanuvchi botni bloklagan
        logger.info("Foydalanuvchi botni bloklagan: %s", exc)
        return True

    logger.error("Bot xatosi: %r", exc, exc_info=exc)
    update = event.update
    try:
        if update.message:
            await update.message.answer("⚠️ Texnik xatolik yuz berdi. Iltimos, qayta urinib ko'ring yoki /start ni bosing.")
        elif update.callback_query:
            await update.callback_query.answer("⚠️ Texnik xatolik yuz berdi.", show_alert=True)
    except Exception:
        pass
    return True
