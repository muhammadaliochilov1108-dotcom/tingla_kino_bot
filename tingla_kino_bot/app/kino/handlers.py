import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.config import settings
from app.kino.cards import movie_card
from app.kino.database import get_lang, set_lang
from app.kino.keyboards import card_keyboard, lang_keyboard
from app.kino.texts import DATA_LANG, T
from app.kino.tmdb import tmdb

logger = logging.getLogger(__name__)
router = Router(name="kino_router")
KINO_BUTTON = "🎬 Kino qidirish"
CHOOSE = "Tilni tanlang / Выберите язык / Choose a language:"
NOT_CONFIGURED = "🎬 Kino bo'limi hozircha sozlanmagan (administrator .env fayliga TMDB_API_KEY yozishi kerak)."


class KinoStates(StatesGroup):
    query = State()


async def send_card(message: Message, movie_id: int, lang: str, others=()):
    text, buttons, poster = await movie_card(movie_id, lang)
    markup = card_keyboard(buttons, others, lang)
    if poster:
        # Rasm izohi (caption) 1024 belgidan oshmasligi kerak
        caption = text if len(text) <= 1024 else None
        try:
            if caption:
                return await message.answer_photo(poster, caption=caption, parse_mode="HTML", reply_markup=markup)
            await message.answer_photo(poster)
        except TelegramAPIError:
            logger.warning("Poster yuborilmadi", exc_info=True)
    await message.answer(text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)


@router.message(F.text == KINO_BUTTON)
async def open_kino(message: Message, state: FSMContext):
    await state.clear()
    if not settings.TMDB_API_KEY:
        return await message.answer(NOT_CONFIGURED)
    lang = await get_lang(message.from_user.id)
    if not lang:
        return await message.answer(CHOOSE, reply_markup=lang_keyboard())
    await state.set_state(KinoStates.query)
    await message.answer(T[lang]["ask"], parse_mode="HTML")


@router.message(Command("lang"))
async def choose(message: Message):
    await message.answer(CHOOSE, reply_markup=lang_keyboard())


@router.callback_query(F.data == "kino_change")
async def change_lang(call: CallbackQuery):
    await call.answer()
    if call.message:
        await call.message.answer(CHOOSE, reply_markup=lang_keyboard())


@router.callback_query(F.data.startswith("kino_lang:"))
async def chosen(call: CallbackQuery, state: FSMContext):
    lang = call.data.split(":", 1)[1]
    if lang not in T:
        lang = "uz"
    await set_lang(call.from_user.id, lang)
    await call.answer()
    if not settings.TMDB_API_KEY:
        if call.message:
            await call.message.answer(NOT_CONFIGURED)
        return
    await state.set_state(KinoStates.query)
    if call.message:
        try:
            await call.message.edit_text(T[lang]["ask"], parse_mode="HTML")
        except TelegramAPIError:
            await call.message.answer(T[lang]["ask"], parse_mode="HTML")


@router.message(KinoStates.query, F.text, ~F.text.startswith("/"))
async def search(message: Message):
    lang = await get_lang(message.from_user.id) or "uz"
    t = T[lang]
    query = message.text.strip()[:100]
    if len(query) < 2:
        return await message.answer(t["ask"], parse_mode="HTML")
    status = await message.answer(t["searching"])
    try:
        params = {"query": query, "include_adult": "false"}
        results = (await tmdb("/search/movie", language=DATA_LANG[lang], **params)).get("results")
        if not results and DATA_LANG[lang] != "en-US":
            results = (await tmdb("/search/movie", language="en-US", **params)).get("results")
        if not results:
            return await status.edit_text(t["not_found"])
        await send_card(message, results[0]["id"], lang, results[1:6])
        await status.delete()
    except Exception:
        logger.exception("Kino qidirishda xatolik")
        try:
            await status.edit_text(t["error"])
        except TelegramAPIError:
            pass


@router.callback_query(F.data.startswith("kino_m:"))
async def show_movie(call: CallbackQuery):
    lang = await get_lang(call.from_user.id) or "uz"
    try:
        movie_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        return await call.answer()
    await call.answer(T[lang]["searching"])
    if not call.message:
        return
    try:
        await send_card(call.message, movie_id, lang)
    except Exception:
        logger.exception("Kino kartasida xatolik")
        await call.message.answer(T[lang]["error"])
