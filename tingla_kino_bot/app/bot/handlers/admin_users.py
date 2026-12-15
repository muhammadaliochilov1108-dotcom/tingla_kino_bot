"""Admin panel: statistika, foydalanuvchilar, VIP sozlamalari va to'lovlar."""
import logging
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from app.bot.filters import IsAdminFilter
from app.bot.keyboards import cancel_kb, main_menu_kb, nav_row
from app.bot.states import AdminStates
from app.bot.utils import esc, safe_answer_callback, safe_edit_or_answer
from app.db.database import async_session, norm_text
from app.db.models import DailyUsage, Favorite, Payment, Playlist, Track, User
from app.services import vip

logger = logging.getLogger(__name__)
router = Router(name="admin_users_router")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

PAGE_SIZE = 10
SETTING_NAMES = {
    "free_limit": "Bepul kunlik limit",
    "price_30": "1 oylik narx",
    "price_90": "3 oylik narx",
    "price_365": "1 yillik narx",
}


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


BACK = [_button("⬅️ Admin menyu", "adm:menu")]


# --- STATISTIKA ---
@router.callback_query(F.data == "adm:stats")
async def cb_stats(callback: CallbackQuery) -> None:
    now = vip.utcnow()
    day, week, month = (now - timedelta(days=n) for n in (1, 7, 30))
    paid = Payment.refunded.is_(False)
    async with async_session() as session:

        async def value(query) -> int:
            return await session.scalar(query) or 0

        users = select(func.count(User.id))
        stars = select(func.sum(Payment.stars)).where(paid)
        text = (
            "📊 <b>Statistika</b>\n\n"
            f"👥 Foydalanuvchilar: <b>{await value(users)}</b>\n"
            f"   • yangi: 24 soatda +{await value(users.where(User.created_at >= day))}, "
            f"7 kunda +{await value(users.where(User.created_at >= week))}\n"
            f"   • faol: 24 soatda {await value(users.where(User.last_seen_at >= day))}, "
            f"7 kunda {await value(users.where(User.last_seen_at >= week))}\n"
            f"   • bloklangan: {await value(users.where(User.is_banned.is_(True)))}\n\n"
            f"💎 Faol VIP: <b>{await value(users.where(User.vip_until > now))}</b>\n"
            f"💰 Tushum: <b>{await value(stars)} ⭐</b> "
            f"(30 kunda {await value(stars.where(Payment.created_at >= month))} ⭐)\n\n"
            f"⬇️ Bugungi yuklashlar: <b>{await value(select(func.sum(DailyUsage.count)).where(DailyUsage.day == vip.today()))}</b>\n"
            f"🎵 Faol treklar: {await value(select(func.count(Track.id)).where(Track.is_active.is_(True)))}, "
            f"tinglashlar: {await value(select(func.sum(Track.plays_count)))}\n"
            f"📂 Pleylistlar: {await value(select(func.count(Playlist.id)))}, "
            f"❤️ sevimlilar: {await value(select(func.count(Favorite.id)))}"
        )
    await safe_edit_or_answer(callback, text, reply_markup=_kb([_button("🔄 Yangilash", "adm:stats")], BACK))
    await safe_answer_callback(callback)


# --- FOYDALANUVCHILAR ---
def _user_label(user: User) -> str:
    icon = "🚫" if user.is_banned else "💎" if vip.is_vip(user) else "👤"
    return f"{icon} {user.full_name[:40]}" + (f" @{user.username}" if user.username else "")


@router.callback_query(F.data.startswith("adm:users:"))
async def cb_users(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    _, _, kind, page = callback.data.split(":")
    page = int(page)
    query = select(User).order_by(User.id.desc())
    if kind == "vip":
        query = select(User).where(User.vip_until > vip.utcnow()).order_by(User.vip_until)
    async with async_session() as session:
        users = (await session.scalars(query.offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1))).all()
    title = "💎 <b>VIP foydalanuvchilar</b>" if kind == "vip" else "👥 <b>Foydalanuvchilar</b> (yangilari birinchi)"
    other = _button("👥 Hammasi", "adm:users:all:0") if kind == "vip" else _button("💎 Faqat VIP", "adm:users:vip:0")
    await safe_edit_or_answer(
        callback,
        title if users else f"{title}\n\nHozircha hech kim yo'q.",
        reply_markup=_kb(
            *([_button(_user_label(u), f"adm:u:{u.id}")] for u in users[:PAGE_SIZE]),
            *nav_row(f"adm:users:{kind}", page, len(users) > PAGE_SIZE),
            [_button("🔍 Qidirish", "adm:find"), other],
            BACK,
        ),
    )
    await safe_answer_callback(callback)


@router.callback_query(F.data == "adm:find")
async def cb_find(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.find_user)
    if callback.message:
        await callback.message.answer(
            "🔍 Foydalanuvchining Telegram ID raqami, @username yoki ismini yozing:", reply_markup=cancel_kb()
        )
    await safe_answer_callback(callback)


@router.message(AdminStates.find_user, F.text)
async def process_find(message: Message, state: FSMContext) -> None:
    needle = norm_text(message.text.strip().lstrip("@"))
    if not needle:
        await message.answer("ID, @username yoki ism yozing:")
        return
    conditions = [
        func.norm_text(User.username).contains(needle, autoescape=True),
        func.norm_text(User.full_name).contains(needle, autoescape=True),
    ]
    if needle.isascii() and needle.isdigit() and len(needle) < 19:
        conditions.append(User.telegram_id == int(needle))
    async with async_session() as session:
        users = (await session.scalars(select(User).where(or_(*conditions)).order_by(User.id.desc()).limit(20))).all()
    if not users:
        await message.answer("😔 Topilmadi. Boshqacha yozib ko'ring yoki /cancel ni bosing.")
        return
    await state.clear()
    await message.answer("🔍 Qidiruv tugadi.", reply_markup=main_menu_kb(True))
    await message.answer(
        f"Topildi: {len(users)}", reply_markup=_kb(*([_button(_user_label(u), f"adm:u:{u.id}")] for u in users), BACK)
    )


async def _show_user(callback: CallbackQuery, user_id: int) -> None:
    async with async_session() as session:
        user = await session.get(User, user_id)
        if not user:
            await safe_answer_callback(callback, "Foydalanuvchi topilmadi.", show_alert=True)
            return
        stars = await session.scalar(
            select(func.sum(Payment.stars)).where(Payment.user_id == user_id, Payment.refunded.is_(False))
        )
        downloads = await session.scalar(select(func.sum(DailyUsage.count)).where(DailyUsage.user_id == user_id))

    status = f"💎 VIP: {vip.fmt_date(user.vip_until)} gacha" if user.vip_until and vip.is_vip(user) else "🆓 Oddiy tarif"
    if user.is_admin:
        status = "👑 Admin"
    if user.is_banned:
        status += "\n🚫 <b>Bloklangan</b>"
    seen = vip.fmt_date(user.last_seen_at) if user.last_seen_at else "noma'lum"
    text = (
        f"👤 <b>{esc(user.full_name)}</b>" + (f" @{esc(user.username)}" if user.username else "") + "\n"
        f"🆔 <code>{user.telegram_id}</code>\n{status}\n\n"
        f"📅 Qo'shilgan: {vip.fmt_date(user.created_at)}\n"
        f"🕓 Oxirgi faollik: {seen}\n"
        f"⬇️ Yuklashlar: {downloads or 0}\n💰 To'lagan: {stars or 0} ⭐"
    )
    rows = [[_button(f"💎 +{days} kun", f"adm:vip:{user_id}:{days}") for days in (7, 30, 365)]]
    if user.vip_until:
        rows.append([_button("➖ VIP ni olib tashlash", f"adm:unvip:{user_id}")])
    actions = [_button("✉️ Xabar yozish", f"adm:msg:{user_id}")]
    if not user.is_admin:
        actions.append(_button("✅ Blokdan chiqarish" if user.is_banned else "🚫 Bloklash", f"adm:ban:{user_id}"))
    rows += [actions, [_button("⬅️ Foydalanuvchilar", "adm:users:all:0")]]
    await safe_edit_or_answer(callback, text, reply_markup=_kb(*rows))


@router.callback_query(F.data.startswith("adm:u:"))
async def cb_user(callback: CallbackQuery) -> None:
    await _show_user(callback, int(callback.data.split(":")[2]))
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("adm:vip:"))
async def cb_grant_vip(callback: CallbackQuery, bot: Bot) -> None:
    _, _, user_id, days = callback.data.split(":")
    user = await vip.extend_vip(int(user_id), int(days))
    if not user:
        await safe_answer_callback(callback, "Foydalanuvchi topilmadi.", show_alert=True)
        return
    try:
        await bot.send_message(
            user.telegram_id, f"🎁 Sizga VIP berildi! Muddati: {vip.fmt_date(user.vip_until)} gacha. Batafsil: /vip"
        )
        note = "VIP berildi, foydalanuvchi xabardor qilindi"
    except TelegramAPIError:
        note = "VIP berildi, lekin foydalanuvchiga xabar yetmadi"
    await _show_user(callback, user.id)
    await safe_answer_callback(callback, note)


@router.callback_query(F.data.startswith("adm:unvip:"))
async def cb_remove_vip(callback: CallbackQuery) -> None:
    user_id = int(callback.data.split(":")[2])
    await vip.remove_vip(user_id)
    await _show_user(callback, user_id)
    await safe_answer_callback(callback, "VIP olib tashlandi")


@router.callback_query(F.data.startswith("adm:ban:"))
async def cb_toggle_ban(callback: CallbackQuery) -> None:
    user_id = int(callback.data.split(":")[2])
    async with async_session() as session:
        user = await session.get(User, user_id)
        if not user or user.is_admin:
            await safe_answer_callback(callback, "Bu foydalanuvchini bloklab bo'lmaydi.", show_alert=True)
            return
        user.is_banned = not user.is_banned
        await session.commit()
    await _show_user(callback, user_id)
    await safe_answer_callback(callback, "Bloklandi" if user.is_banned else "Blokdan chiqarildi")


@router.callback_query(F.data.startswith("adm:msg:"))
async def cb_message_user(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.message_user)
    await state.set_data({"user_id": int(callback.data.split(":")[2])})
    if callback.message:
        await callback.message.answer("✉️ Foydalanuvchiga yuboriladigan xabarni yuboring:", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(AdminStates.message_user)
async def process_message_user(message: Message, state: FSMContext, bot: Bot) -> None:
    user_id = (await state.get_data())["user_id"]
    await state.clear()
    async with async_session() as session:
        user = await session.get(User, user_id)
    try:
        await bot.send_message(user.telegram_id, "💬 Admindan xabar:")
        await bot.copy_message(user.telegram_id, from_chat_id=message.chat.id, message_id=message.message_id)
        result = "✅ Xabar yetkazildi."
    except TelegramAPIError as exc:
        logger.info("Foydalanuvchiga xabar yetmadi: %s", exc)
        result = "❌ Yetkazib bo'lmadi: foydalanuvchi botni bloklagan bo'lishi mumkin."
    await message.answer(result, reply_markup=main_menu_kb(True))


# --- VIP SOZLAMALARI ---
async def _config_view() -> tuple[str, InlineKeyboardMarkup]:
    config = await vip.get_settings()
    rows = []
    for key, name in SETTING_NAMES.items():
        if key == "free_limit":
            shown = f"{config[key]} ta" if config[key] else "cheksiz"
        else:
            shown = f"{config[key]} ⭐"
        rows.append([_button(f"✏️ {name}: {shown}", f"adm:set:{key}")])
    return "⚙️ <b>VIP va limit sozlamalari</b>\n\nO'zgartirish uchun bosing:", _kb(*rows, BACK)


@router.callback_query(F.data == "adm:config")
async def cb_config(callback: CallbackQuery) -> None:
    text, kb = await _config_view()
    await safe_edit_or_answer(callback, text, reply_markup=kb)
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("adm:set:"))
async def cb_set(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":")[2]
    if key not in SETTING_NAMES:
        await safe_answer_callback(callback)
        return
    await state.set_state(AdminStates.setting)
    await state.set_data({"key": key})
    hint = "0 dan 1000 gacha, 0 — cheksiz" if key == "free_limit" else "1 dan 10000 gacha, Stars (⭐) da"
    if callback.message:
        await callback.message.answer(f"✏️ {SETTING_NAMES[key]}: yangi sonni yozing ({hint}).", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(AdminStates.setting)
async def process_setting(message: Message, state: FSMContext) -> None:
    key = (await state.get_data())["key"]
    low, high = (0, 1000) if key == "free_limit" else (1, 10000)
    raw = (message.text or "").strip()
    if not (raw.isascii() and raw.isdigit() and low <= int(raw[:9]) <= high):
        await message.answer(f"⚠️ {low} dan {high} gacha butun son yozing.")
        return
    await vip.set_setting(key, int(raw))
    await state.clear()
    await message.answer("✅ Saqlandi.", reply_markup=main_menu_kb(True))
    text, kb = await _config_view()
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


# --- TO'LOVLAR ---
@router.callback_query(F.data.startswith("adm:pays:"))
async def cb_payments(callback: CallbackQuery) -> None:
    page = int(callback.data.split(":")[2])
    async with async_session() as session:
        rows = (
            await session.execute(
                select(Payment, User)
                .join(User, User.id == Payment.user_id)
                .order_by(Payment.id.desc())
                .offset(page * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
    await safe_edit_or_answer(
        callback,
        "💰 <b>To'lovlar</b>" if rows else "💰 Hozircha to'lovlar yo'q.",
        reply_markup=_kb(
            *(
                [
                    _button(
                        f"{'↩️' if p.refunded else '✅'} {vip.fmt_date(p.created_at)} • {p.stars} ⭐ • {u.full_name[:25]}",
                        f"adm:pay:{p.id}",
                    )
                ]
                for p, u in rows[:PAGE_SIZE]
            ),
            *nav_row("adm:pays", page, len(rows) > PAGE_SIZE),
            BACK,
        ),
    )
    await safe_answer_callback(callback)


async def _payment(payment_id: int) -> tuple[Payment, User] | None:
    async with async_session() as session:
        row = (
            await session.execute(
                select(Payment, User).join(User, User.id == Payment.user_id).where(Payment.id == payment_id)
            )
        ).first()
    return (row[0], row[1]) if row else None


async def _show_payment(callback: CallbackQuery, confirm: bool = False) -> None:
    found = await _payment(int(callback.data.split(":")[2]))
    if not found:
        await safe_answer_callback(callback, "To'lov topilmadi.", show_alert=True)
        return
    payment, user = found
    text = (
        f"💰 <b>{payment.stars} ⭐</b> — {payment.days} kun\n👤 {esc(user.full_name)}\n"
        f"📅 {vip.fmt_date(payment.created_at)}\n<code>{esc(payment.charge_id)}</code>"
    )
    rows = [[_button("👤 Foydalanuvchi", f"adm:u:{user.id}")]]
    if payment.refunded:
        text += "\n\n↩️ Pul qaytarilgan."
    elif confirm:
        text += f"\n\n⚠️ {payment.stars} ⭐ qaytarilsinmi? VIP muddati {payment.days} kunga qisqaradi."
        rows.insert(0, [_button("↩️ Ha, qaytarilsin", f"adm:refok:{payment.id}"), _button("Yo'q", f"adm:pay:{payment.id}")])
    else:
        rows.insert(0, [_button("↩️ Pulni qaytarish", f"adm:ref:{payment.id}")])
    await safe_edit_or_answer(callback, text, reply_markup=_kb(*rows, [_button("⬅️ To'lovlar", "adm:pays:0")]))
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("adm:pay:"))
async def cb_payment(callback: CallbackQuery) -> None:
    await _show_payment(callback)


@router.callback_query(F.data.startswith("adm:ref:"))
async def cb_refund(callback: CallbackQuery) -> None:
    await _show_payment(callback, confirm=True)


@router.callback_query(F.data.startswith("adm:refok:"))
async def cb_refund_confirmed(callback: CallbackQuery, bot: Bot) -> None:
    found = await _payment(int(callback.data.split(":")[2]))
    if found and not found[0].refunded:
        payment, user = found
        try:
            await bot.refund_star_payment(user.telegram_id, payment.charge_id)
        except TelegramBadRequest as exc:
            # Telegram'da qaytarilgan-u, bazaga yozilmay qolgan holat xato emas
            if "ALREADY_REFUNDED" not in str(exc).upper():
                logger.warning("Pul qaytarilmadi: %s", exc)
                await safe_answer_callback(callback, "Telegram pulni qaytarishni rad etdi.", show_alert=True)
                return
        await vip.mark_refunded(payment.id)
    await _show_payment(callback)
