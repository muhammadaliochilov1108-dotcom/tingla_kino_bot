import logging

from aiogram import F, Router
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

router = Router(name="kino_router")
KINO_BUTTON = "🎬 Kino qidirish"
CHOOSE = "Tilni tanlang / Выберите язык / Choose a language:"


class KinoStates(StatesGroup):
    query = State()


async def send_card(message: Message, movie_id: int, lang: str, others=()):
    text, buttons, poster = await movie_card(movie_id, lang)
    markup = card_keyboard(buttons, others, lang)
    if poster:
        try:
            return await message.answer_photo(poster, caption=text, parse_mode="HTML", reply_markup=markup)
        except Exception:
            logging.warning("Poster yuborilmadi", exc_info=True)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(F.text == KINO_BUTTON)
async def open_kino(message: Message, state: FSMContext):
    await state.clear()
    if not settings.TMDB_API_KEY:
        return await message.answer("Kino bo'limi sozlanmagan: .env fayliga TMDB_API_KEY yozing.")
    lang = get_lang(message.from_user.id)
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
    await call.message.answer(CHOOSE, reply_markup=lang_keyboard())


@router.callback_query(F.data.startswith("kino_lang:"))
async def chosen(call: CallbackQuery, state: FSMContext):
    lang = call.data.split(":", 1)[1]
    if lang not in T:
        lang = "uz"
    set_lang(call.from_user.id, lang)
    await state.set_state(KinoStates.query)
    await call.answer()
    await call.message.edit_text(T[lang]["ask"], parse_mode="HTML")


@router.message(KinoStates.query, F.text, ~F.text.startswith("/"))
async def search(message: Message):
    lang = get_lang(message.from_user.id) or "uz"
    t = T[lang]
    status = await message.answer(t["searching"])
    try:
        params = {"query": message.text.strip()[:100], "include_adult": "false"}
        results = (await tmdb("/search/movie", language=DATA_LANG[lang], **params)).get("results")
        if not results and DATA_LANG[lang] != "en-US":
            results = (await tmdb("/search/movie", language="en-US", **params)).get("results")
        if not results:
            return await status.edit_text(t["not_found"])
        await send_card(message, results[0]["id"], lang, results[1:5])
        await status.delete()
    except Exception:
        logging.exception("Kino qidirishda xatolik")
        await status.edit_text(t["error"])


@router.callback_query(F.data.startswith("kino_m:"))
async def show_movie(call: CallbackQuery):
    lang = get_lang(call.from_user.id) or "uz"
    await call.answer()
    try:
        await send_card(call.message, int(call.data.split(":")[1]), lang)
    except Exception:
        logging.exception("Kino kartasida xatolik")
        await call.message.answer(T[lang]["error"])
