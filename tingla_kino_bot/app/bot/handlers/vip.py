import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

from app.bot.keyboards import cancel_kb, main_menu_kb
from app.bot.states import SupportStates
from app.bot.utils import ensure_user, esc, safe_answer_callback, safe_edit_or_answer
from app.config import settings
from app.db.models import User
from app.services import vip

logger = logging.getLogger(__name__)
router = Router(name="vip_router")


async def _vip_view(user: User) -> tuple[str, InlineKeyboardMarkup]:
    config = await vip.get_settings()
    if user.is_admin:
        status = "👑 Siz adminsiz: barcha VIP imkoniyatlar ochiq."
    elif vip.is_vip(user):
        status = f"✅ Sizda VIP bor: <b>{vip.fmt_date(user.vip_until)}</b> gacha."
    else:
        left = await vip.downloads_left(user)
        status = "Hozir: oddiy tarif" + ("." if left is None else f", bugun yana <b>{left}</b> ta yuklash qoldi.")

    limit = f"kuniga {config['free_limit']} ta o'rniga " if config["free_limit"] else ""
    text = (
        f"💎 <b>VIP obuna</b>\n\n{status}\n\n"
        "<b>VIP bilan:</b>\n"
        f"♾ {limit}cheksiz yuklash\n"
        "🎬 Havoladan nafaqat MP3, balki <b>video</b> ham yuklash\n"
        "⚡️ Alohida navbat: bot band bo'lsa ham kutmaysiz\n"
        f"🔀 Bir vaqtda {vip.VIP_PARALLEL_JOBS} tagacha vazifa\n"
        f"🎙 Matn → Ovoz: {vip.FREE_TTS_CHARS} o'rniga {vip.VIP_TTS_CHARS} belgigacha\n\n"
        "To'lov Telegram Stars (⭐) orqali. Muddat amaldagi obuna ustiga qo'shiladi, "
        "avtomatik yechib olinmaydi."
    )
    rows = [
        [InlineKeyboardButton(text=f"💎 {name} — {config[f'price_{days}']} ⭐", callback_data=f"vip_buy:{days}")]
        for days, name in vip.PLANS.items()
    ]
    rows.append([InlineKeyboardButton(text="💬 Adminga yozish / boshqa to'lov usuli", callback_data="vip_support")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("vip"))
@router.message(F.text == "💎 VIP obuna")
async def show_vip(message: Message, state: FSMContext) -> None:
    await state.clear()
    text, kb = await _vip_view(await ensure_user(message.from_user))
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "vip_open")
async def cb_vip_open(callback: CallbackQuery) -> None:
    text, kb = await _vip_view(await ensure_user(callback.from_user))
    await safe_edit_or_answer(callback, text, reply_markup=kb)
    await safe_answer_callback(callback)


# --- TO'LOV ---
@router.callback_query(F.data.startswith("vip_buy:"))
async def cb_buy(callback: CallbackQuery, bot: Bot) -> None:
    days = int(callback.data.split(":")[1])
    if days not in vip.PLANS:
        await safe_answer_callback(callback, "Bu tarif mavjud emas.", show_alert=True)
        return
    price = (await vip.get_settings())[f"price_{days}"]
    await safe_answer_callback(callback)
    await bot.send_invoice(
        callback.from_user.id,
        title=f"VIP obuna — {vip.PLANS[days]}",
        description=f"{settings.APP_NAME}: {days} kunlik VIP. Cheksiz yuklash, havoladan video va alohida navbat.",
        payload=f"vip:{days}",
        currency="XTR",
        prices=[LabeledPrice(label=f"VIP {vip.PLANS[days]}", amount=price)],
    )


def _paid_days(payload: str) -> int | None:
    prefix, _, days = payload.partition(":")
    return int(days) if prefix == "vip" and days.isdigit() and int(days) in vip.PLANS else None


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery) -> None:
    """Pul yechilishidan oldingi oxirgi tekshiruv: narx o'zgargan eski hisob qabul qilinmaydi."""
    user = await ensure_user(query.from_user)
    days = _paid_days(query.invoice_payload)
    price = (await vip.get_settings()).get(f"price_{days}")
    ok = not user.is_banned and query.currency == "XTR" and price == query.total_amount
    await query.answer(ok=ok, error_message=None if ok else "Bu hisob eskirgan. /vip orqali yangisini oling.")


@router.message(F.successful_payment)
async def successful_payment(message: Message, bot: Bot) -> None:
    payment = message.successful_payment
    user = await ensure_user(message.from_user)
    days = _paid_days(payment.invoice_payload)
    if days is None:
        logger.error("Noma'lum to'lov: %s", payment.telegram_payment_charge_id)
        return
    updated = await vip.record_payment(user.id, days, payment.total_amount, payment.telegram_payment_charge_id)
    if not updated:
        return
    await message.answer(
        f"🎉 To'lov qabul qilindi! VIP <b>{vip.fmt_date(updated.vip_until)}</b> gacha faol. Rahmat!",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )
    await _notify_admins(
        bot,
        f"💰 Yangi to'lov: <b>{payment.total_amount} ⭐</b> ({vip.PLANS[days]})\n👤 {esc(user.full_name)}",
        user.id,
    )


@router.message(F.refunded_payment)
async def refunded_payment(_: Message) -> None:
    """Telegram'ning xizmat xabari; hisob-kitob admin panelida qilinadi."""


# --- ADMINGA MUROJAAT ---
async def _notify_admins(bot: Bot, text: str, user_id: int) -> int:
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="👤 Foydalanuvchini ochish", callback_data=f"adm:u:{user_id}")]]
    )
    delivered = 0
    for admin_id in settings.admin_id_list:
        try:
            await bot.send_message(admin_id, text, parse_mode="HTML", reply_markup=kb)
            delivered += 1
        except TelegramAPIError as exc:
            logger.warning("Adminga xabar yetmadi (%s): %s", admin_id, exc)
    return delivered


async def _ask_support(message: Message, state: FSMContext) -> None:
    await state.set_state(SupportStates.message)
    await message.answer(
        "💬 Savolingizni bitta xabarda yuboring (matn yoki chek rasmi): to'lov muammosi, pulni qaytarish yoki boshqa usulda to'lash. "
        "Admin shu bot orqali javob beradi.",
        reply_markup=cancel_kb(),
    )


@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message, state: FSMContext) -> None:
    await _ask_support(message, state)


@router.callback_query(F.data == "vip_support")
async def cb_support(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_answer_callback(callback)
    if callback.message:
        await _ask_support(callback.message, state)


@router.message(SupportStates.message)
async def process_support(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    username = f" @{esc(user.username)}" if user.username else ""
    text = f"💬 <b>Murojaat</b>\n👤 {esc(user.full_name)}{username}\n\n{esc((message.text or message.caption or '')[:3000])}"
    delivered = await _notify_admins(bot, text, user.id)
    if not message.text:  # masalan, to'lov cheki rasmi
        for admin_id in settings.admin_id_list:
            try:
                await bot.copy_message(admin_id, from_chat_id=message.chat.id, message_id=message.message_id)
            except TelegramAPIError as exc:
                logger.warning("Murojaat fayli adminga yetmadi (%s): %s", admin_id, exc)
    await message.answer(
        "✅ Xabaringiz adminga yuborildi." if delivered else "❌ Hozir adminga yetkazib bo'lmadi. Keyinroq urinib ko'ring.",
        reply_markup=main_menu_kb(user.is_admin),
    )
