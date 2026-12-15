import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.bot.utils import safe_answer_callback, safe_delete, safe_edit_or_answer, safe_edit_text
from app.config import settings
from app.kino.cards import movie_card
from app.kino.database import get_lang, set_lang
from app.kino.keyboards import ask_keyboard, card_keyboard, lang_keyboard, result_rows
from app.kino.texts import DATA_LANG, T
from app.kino.tmdb import TmdbError, tmdb

logger = logging.getLogger(__name__)
router = Router(name="kino_router")
KINO_BUTTON = "🎬 Kino qidirish"
NOT_CONFIGURED = "Kino bo'limi sozlanmagan: .env fayliga TMDB_API_KEY yozing."
CHOOSE = "Tilni tanlang / Выберите язык / Choose a language:"


class KinoStates(StatesGroup):
    query = State()


async def send_card(message: Message, movie_id: int, lang: str, others=(), kind: str = "movie"):
    text, buttons, poster = await movie_card(movie_id, lang, kind)
    markup = card_keyboard(buttons, others, lang)
    if poster:
        try:
            await message.answer_photo(poster, caption=text, parse_mode="HTML", reply_markup=markup)
            return
        except TelegramAPIError as exc:
            logger.warning("Poster yuborilmadi: %s", exc)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(F.text == KINO_BUTTON)
async def open_kino(message: Message, state: FSMContext):
    await state.clear()
    if not settings.TMDB_API_KEY:
        await message.answer(NOT_CONFIGURED)
        return
    lang = get_lang(message.from_user.id)
    if not lang:
        await message.answer(CHOOSE, reply_markup=lang_keyboard())
        return
    await state.set_state(KinoStates.query)
    await message.answer(T[lang]["ask"], parse_mode="HTML", reply_markup=ask_keyboard(lang))


@router.message(Command("lang"))
async def choose(message: Message):
    await message.answer(CHOOSE, reply_markup=lang_keyboard())


@router.callback_query(F.data == "kino_change")
async def change_lang(call: CallbackQuery):
    await safe_answer_callback(call)
    if call.message:
        await call.message.answer(CHOOSE, reply_markup=lang_keyboard())


@router.callback_query(F.data.startswith("kino_lang:"))
async def chosen(call: CallbackQuery, state: FSMContext):
    lang = call.data.split(":", 1)[1]
    if lang not in T:
        lang = "uz"
    set_lang(call.from_user.id, lang)
    if not settings.TMDB_API_KEY:
        await safe_answer_callback(call, NOT_CONFIGURED, show_alert=True)
        return
    await state.set_state(KinoStates.query)
    await safe_edit_or_answer(call, T[lang]["ask"], reply_markup=ask_keyboard(lang))
    await safe_answer_callback(call)


async def _search(query: str, data_lang: str) -> list[dict]:
    data = await tmdb("/search/multi", query=query, language=data_lang, include_adult="false")
    return [r for r in data.get("results", []) if r.get("media_type") in ("movie", "tv")]


@router.message(KinoStates.query, F.text, ~F.text.startswith("/"))
async def search(message: Message):
    lang = get_lang(message.from_user.id) or "uz"
    t = T[lang]
    status = await message.answer(t["searching"])
    try:
        query = message.text.strip()[:100]
        results = await _search(query, DATA_LANG[lang])
        if not results and DATA_LANG[lang] != "en-US":
            results = await _search(query, "en-US")
        if not results:
            await safe_edit_text(status, t["not_found"])
            return
        best = results[0]
        await send_card(message, best["id"], lang, results[1:6], best["media_type"])
    except Exception:
        logger.exception("Kino qidirishda xatolik")
        await safe_edit_text(status, t["error"])
        return
    await safe_delete(status)


@router.callback_query(F.data == "kino_trend")
async def trending(call: CallbackQuery, state: FSMContext):
    lang = get_lang(call.from_user.id) or "uz"
    await safe_answer_callback(call)
    if not call.message:
        return
    await state.set_state(KinoStates.query)
    try:
        data = await tmdb("/trending/all/week", language=DATA_LANG[lang])
    except TmdbError as exc:
        logger.warning("%s", exc)
        await call.message.answer(T[lang]["error"])
        return
    results = [r for r in data.get("results", []) if r.get("media_type") in ("movie", "tv")]
    await call.message.answer(
        T[lang]["trending"], reply_markup=InlineKeyboardMarkup(inline_keyboard=result_rows(results[:10]))
    )


@router.callback_query(F.data.startswith("kino_m:"))
async def show_movie(call: CallbackQuery, state: FSMContext):
    lang = get_lang(call.from_user.id) or "uz"
    await safe_answer_callback(call)
    if not call.message:
        return
    await state.set_state(KinoStates.query)  # karta ostida "boshqa kino nomini yozing" deyilgan
    parts = call.data.split(":")  # kino_m:tv:123; eski xabarlarda turi yozilmagan: kino_m:123
    try:
        await send_card(call.message, int(parts[-1]), lang, kind="tv" if "tv" in parts else "movie")
    except Exception:
        logger.exception("Kino kartasida xatolik")
        await call.message.answer(T[lang]["error"])
