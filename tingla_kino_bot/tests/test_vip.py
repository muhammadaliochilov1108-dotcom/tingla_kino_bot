import asyncio
from datetime import timedelta

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import PhotoSize, SuccessfulPayment
from sqlalchemy import func, select, text, update

from app.bot.handlers import admin, user
from app.db.database import Base, async_session, engine, init_db
from app.db.models import Payment, User
from app.services import vip
from app.services.media_downloader import DownloadedAudio

pytestmark = pytest.mark.asyncio
ADMIN_ID = 111222333
METHOD = SendMessage(chat_id=1, text="x")


async def get_user(telegram_id=1) -> User:
    async with async_session() as session:
        return await session.scalar(select(User).where(User.telegram_id == telegram_id))


def paid(charge="c1", days=30, stars=100):
    return SuccessfulPayment(
        currency="XTR", total_amount=stars, invoice_payload=f"vip:{days}",
        telegram_payment_charge_id=charge, provider_payment_charge_id="",
    )


@pytest.fixture
def downloads(monkeypatch, tmp_path):
    seen = []

    async def download(url, kind="audio", vip=False):
        folder = tmp_path / str(len(seen))
        folder.mkdir()
        seen.append((kind, vip))
        path = folder / "a.mp3"
        path.write_bytes(b"x")
        return DownloadedAudio(path, folder, "t", "a", 60)

    monkeypatch.setattr(user, "download_from_url", download)
    return seen


async def test_purchase_flow(client, texts):
    assert "vip_buy:30" in texts(await client.send("💎 VIP obuna"))
    invoice = (await client.press("vip_buy:30"))[-1]
    assert (invoice.currency, invoice.prices[0].amount, invoice.payload) == ("XTR", 100, "vip:30")

    assert await client.pre_checkout("vip:30", 100) is True
    assert await client.pre_checkout("vip:30", 1) is False
    assert await client.pre_checkout("vip:9999", 100) is False

    calls = await client.send(successful_payment=paid())
    assert "To'lov qabul qilindi" in texts(calls)
    assert any(c.chat_id == ADMIN_ID for c in calls)
    first = (await get_user()).vip_until
    assert timedelta(days=29) < first - vip.utcnow() <= timedelta(days=30)

    await client.send(successful_payment=paid())  # Telegram takror yuborsa ikki marta berilmaydi
    assert (await get_user()).vip_until == first
    await client.send(successful_payment=paid("c2", 90, 250))  # ustiga qo'shiladi
    assert (await get_user()).vip_until == first + timedelta(days=90)


async def test_free_limit_and_vip_unlimited(client, texts, downloads):
    await vip.set_setting("free_limit", 2)
    for _ in range(2):
        await client.send("https://youtu.be/a")
    assert "vip_open" in texts(await client.send("https://youtu.be/a"))
    assert downloads == [("audio", False)] * 2

    await vip.extend_vip((await get_user()).id, 30)
    data = (await client.send("https://youtu.be/a"))[-1].reply_markup.inline_keyboard[0]
    await client.press(data[0].callback_data)
    names = [type(c).__name__ for c in await client.press(data[1].callback_data)]
    assert "SendVideo" in names
    assert downloads[2:] == [("audio", True), ("video", True)]

    await vip.remove_vip((await get_user()).id)
    assert "faqat 💎 VIP" in texts(await client.press(data[1].callback_data))


async def test_zero_limit_means_unlimited(client):
    await client.send("/start")
    await vip.set_setting("free_limit", 0)
    assert await vip.downloads_left(await get_user()) is None


async def test_parallel_downloads_are_all_counted(client):
    await client.send("/start")
    current = await get_user()
    await asyncio.gather(*(vip.count_download(current) for _ in range(5)))
    assert await vip.downloads_left(current) == 5


async def test_admin_manages_user(client, texts):
    await client.send("/start")
    uid = (await get_user()).id
    assert f"adm:u:{uid}" in texts(await client.press("adm:users:all:0", uid=ADMIN_ID))
    for query in ("1", "@ALI", "ali"):
        await client.press("adm:find", uid=ADMIN_ID)
        assert f"adm:u:{uid}" in texts(await client.send(query, uid=ADMIN_ID))

    out = texts(await client.press(f"adm:vip:{uid}:30", uid=ADMIN_ID))
    assert "Sizga VIP berildi" in out and "gacha" in out
    assert f"adm:u:{uid}" in texts(await client.press("adm:users:vip:0", uid=ADMIN_ID))
    await client.press(f"adm:unvip:{uid}", uid=ADMIN_ID)
    assert not vip.is_vip(await get_user())

    await client.press(f"adm:msg:{uid}", uid=ADMIN_ID)
    assert "yetkazildi" in texts(await client.send("salom", uid=ADMIN_ID))

    await client.press(f"adm:ban:{uid}", uid=ADMIN_ID)
    assert await client.send("/start") == []
    assert "foydalana olmaysiz" in texts(await client.press("genres_back"))
    assert await client.pre_checkout("vip:30", 100) is False
    await client.press(f"adm:ban:{uid}", uid=ADMIN_ID)
    assert await client.send("/start")


async def test_regular_user_cannot_use_admin_actions(client):
    await client.send("/start")
    uid = (await get_user()).id
    await client.press(f"adm:vip:{uid}:365")
    await client.press("adm:set:price_30")
    await client.send("1")
    assert not vip.is_vip(await get_user())
    assert (await vip.get_settings())["price_30"] == 100


async def test_admin_changes_price(client, texts):
    await client.press("adm:set:price_30", uid=ADMIN_ID)
    for bad in ("0", "abc", "-5", "99999999999"):
        assert "butun son" in texts(await client.send(bad, uid=ADMIN_ID))
    assert "1 oylik narx: 150" in texts(await client.send("150", uid=ADMIN_ID))
    assert await client.pre_checkout("vip:30", 100) is False  # eski narxdagi hisob
    assert await client.pre_checkout("vip:30", 150) is True


async def test_refund(client, texts):
    await client.send(successful_payment=paid())
    async with async_session() as session:
        payment_id = await session.scalar(select(Payment.id))
    assert f"adm:pay:{payment_id}" in texts(await client.press("adm:pays:0", uid=ADMIN_ID))

    client.fail("RefundStarPayment", TelegramBadRequest(METHOD, "nope"))
    assert "rad etdi" in texts(await client.press(f"adm:refok:{payment_id}", uid=ADMIN_ID))
    assert vip.is_vip(await get_user())

    assert "qaytarilgan" in texts(await client.press(f"adm:refok:{payment_id}", uid=ADMIN_ID))
    assert not vip.is_vip(await get_user())
    again = [type(c).__name__ for c in await client.press(f"adm:refok:{payment_id}", uid=ADMIN_ID)]
    assert "RefundStarPayment" not in again


async def test_stats_show_income(client, texts):
    await client.send(successful_payment=paid())
    out = texts(await client.press("adm:stats", uid=ADMIN_ID))
    assert "100 ⭐" in out and "Faol VIP: <b>1</b>" in out


async def test_support_reaches_admin(client, texts):
    await client.press("vip_support")
    assert "bekor qilindi" in texts(await client.send("❌ Bekor qilish"))
    await client.send("/paysupport")
    photo = [PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)]
    calls = await client.send(photo=photo, caption="chek")
    assert [type(c).__name__ for c in calls] == ["SendMessage", "CopyMessage", "SendMessage"]
    assert "chek" in calls[0].text and calls[0].chat_id == ADMIN_ID


async def test_broadcast_to_vip_only(client):
    await client.send("/start", uid=1)
    await client.send("/start", uid=2)
    await vip.extend_vip((await get_user(2)).id, 5)
    await client.press("adm:broadcast", uid=ADMIN_ID)
    await client.send("<b>VIP</b>", uid=ADMIN_ID)
    await client.press("adm_bc:vip", uid=ADMIN_ID)
    await asyncio.gather(*admin._background_tasks)
    assert [c.chat_id for c in client.session.calls if getattr(c, "text", "") == "<b>VIP</b>"] == [ADMIN_ID, 2]


async def test_expiry_reminder_is_sent_once(client):
    await client.send("/start")
    async with async_session() as session:
        await session.execute(update(User).values(vip_until=vip.utcnow() + timedelta(hours=5)))
        await session.commit()
    start = len(client.session.calls)
    await vip.remind_expiring(client.bot)
    await vip.remind_expiring(client.bot)
    assert len(client.session.calls) - start == 1


async def test_old_database_gets_new_columns(client):
    await client.send("/start")
    async with engine.begin() as conn:
        for name in ("vip_until", "vip_reminded", "is_banned", "last_seen_at"):
            await conn.execute(text(f"ALTER TABLE users DROP COLUMN {name}"))
        for table in ("payments", "daily_usage", "bot_settings"):
            await conn.run_sync(Base.metadata.tables[table].drop)
    await init_db()
    assert (await get_user()).is_banned is False
    async with async_session() as session:
        assert await session.scalar(select(func.count(Payment.id))) == 0
