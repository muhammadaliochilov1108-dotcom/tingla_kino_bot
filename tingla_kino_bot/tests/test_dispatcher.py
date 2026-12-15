"""Dispatcher'ni haqiqiy Telegram'siz sinash: Bot API so'rovlari soxta sessiyada yoziladi."""
from datetime import datetime

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app.db.database import init_db
from app.db.seed import seed_database
from app.polling import build_dispatcher

USER_ID = 555
ADMIN_ID = 111222333


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, SendMessage):
            return Message(
                message_id=len(self.calls),
                date=datetime.now(),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        return True

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        yield b""

    async def close(self):
        pass


def _message(text: str, user_id: int = USER_ID) -> Update:
    user = User(id=user_id, is_bot=False, first_name="Test")
    msg = Message(
        message_id=1,
        date=datetime.now(),
        chat=Chat(id=user_id, type="private"),
        from_user=user,
        text=text,
    )
    return Update(update_id=1, message=msg)


def _callback(data: str, user_id: int = USER_ID) -> Update:
    user = User(id=user_id, is_bot=False, first_name="Test")
    msg = Message(message_id=2, date=datetime.now(), chat=Chat(id=user_id, type="private"), text="x")
    return Update(
        update_id=2,
        callback_query=CallbackQuery(id="cb1", from_user=user, chat_instance="ci", data=data, message=msg),
    )


_DP = None  # routerlar faqat bitta dispatcher'ga ulanishi mumkin


@pytest.fixture
async def env():
    global _DP
    await init_db()
    await seed_database()
    if _DP is None:
        _DP = build_dispatcher()
    session = FakeSession()
    bot = Bot(token="123456:TEST_BOT_TOKEN", session=session)
    return _DP, bot, session


def _texts(session):
    return [m.text for m in session.calls if isinstance(m, SendMessage)]


async def test_start_shows_menu(env):
    dp, bot, session = env
    await dp.feed_update(bot, _message("/start"))
    assert any("xush kelibsiz" in t for t in _texts(session))


async def test_top_charts_and_unknown_callback(env):
    dp, bot, session = env
    await dp.feed_update(bot, _message("🔥 Top-Chartlar"))
    assert any("Top-Chartlar" in t for t in _texts(session))

    await dp.feed_update(bot, _callback("trk:not-a-number"))
    await dp.feed_update(bot, _callback("adm:stats"))  # admin bo'lmagan foydalanuvchi
    assert any(isinstance(m, AnswerCallbackQuery) for m in session.calls)


async def test_admin_stats(env):
    dp, bot, session = env
    await dp.feed_update(bot, _message("/admin", user_id=ADMIN_ID))
    assert any("Admin" in t for t in _texts(session))


async def test_menu_button_resets_state(env):
    dp, bot, session = env
    await dp.feed_update(bot, _message("🔍 Musiqa qidirish"))
    await dp.feed_update(bot, _message("ℹ️ Yordam"))
    assert any("Buyruqlar" in t for t in _texts(session))


async def test_tts_too_long_text_keeps_state(env):
    dp, bot, session = env
    await dp.feed_update(bot, _message("🎙 Matn → Ovoz"))
    await dp.feed_update(bot, _callback("tts_voice:uz-UZ-MadinaNeural"))
    await dp.feed_update(bot, _message("a" * 2000))
    assert any("juda uzun" in t for t in _texts(session))
