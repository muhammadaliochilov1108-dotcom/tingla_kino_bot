from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot.keyboards import main_menu_kb
from app.bot.utils import ensure_user, esc
from app.config import settings

router = Router(name="common_router")


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    text = (
        f"🎧 <b>{esc(settings.APP_NAME)}</b> ga xush kelibsiz, <b>{esc(user.full_name)}</b>!\n\n"
        "💡 Qo'shiq nomini yozing, havola tashlang yoki video yuboring — o'zim tushunib olaman.\n\n"
        "• <b>🎬 Kino qidirish</b> — kino va seriallar: reyting, sana, rejissyor, treyler\n"
        "• <b>🎶 Videodan topish</b> — video, dumaloq video yoki ovoz yuborsangiz, qo'shiqni aniqlab MP3 yoki YouTube videosini topadi\n"
        "• <b>🔍 Musiqa qidirish</b> — qo'shiq nomi yoki ijrochi bo'yicha toping\n"
        "• <b>📥 Havoladan yuklash</b> — YouTube, Instagram, TikTok yoki SoundCloud'dan audio oling\n"
        "• <b>🎙 Matn → Ovoz</b> — matnni o'zbek, rus yoki ingliz tilida ovozga aylantiring\n"
        "• <b>🔥 Top-Chartlar / 🎼 Janrlar</b> — sara treklarni tinglang\n"
        "• <b>❤️ Sevimlilarim / 📂 Pleylistlarim</b> — shaxsiy musiqiy to'plamingiz\n"
        "• <b>💎 VIP obuna</b> — cheksiz yuklash va havoladan video"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb(user.is_admin))


@router.message(Command("cancel"))
@router.message(F.text == "❌ Bekor qilish")
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    await message.answer("❌ Jarayon bekor qilindi.", reply_markup=main_menu_kb(user.is_admin))
