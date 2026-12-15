import os
import sqlite3
import tempfile
from collections import deque
from pathlib import Path

# Haqiqiy .env va bazalarga tegmaslik uchun import'dan oldin majburan o'rnatiladi
_DB = Path(tempfile.mkdtemp(prefix="tingla_test_")) / "test.db"
os.environ.update(
    BOT_TOKEN="123456:TEST_BOT_TOKEN",
    ADMIN_IDS="111222333",
    DATABASE_URL=f"sqlite+aiosqlite:///{_DB.as_posix()}",
    TMDB_API_KEY="test-key",
    ACRCLOUD_HOST="",
    ACRCLOUD_ACCESS_KEY="",
    ACRCLOUD_ACCESS_SECRET="",
)

import pytest
import pytest_asyncio
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Message, PreCheckoutQuery, Update, User

from app.bot import utils
from app.bot.handlers import user as user_handlers
from app.db.database import Base, engine
from app.db.seed import seed_database
from app.kino import database as kino_database
from app.polling import build_dispatcher


class FakeSession(BaseSession):
    """Telegram o'rniga: so'rovlarni yozib oladi, xabar qaytaradi yoki berilgan xatoni ko'taradi."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.errors = {}

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if self.errors.get(name):
            raise self.errors[name].popleft()
        if name in {"AnswerCallbackQuery", "DeleteMessage", "AnswerPreCheckoutQuery", "RefundStarPayment"}:
            return True
        return Message(
            message_id=1000 + len(self.calls),
            date=0,
            chat=Chat(id=getattr(method, "chat_id", 1) or 1, type="private"),
            text=getattr(method, "text", None),
        ).as_(bot)

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""


class Client:
    """Botga foydalanuvchi nomidan xabar yuboradi va javoblarni qaytaradi."""

    def __init__(self, dispatcher):
        self.session = FakeSession()
        self.bot = Bot("123456:TEST_BOT_TOKEN", session=self.session)
        self.dp = dispatcher
        self._id = 0

    def fail(self, method, *errors):
        self.session.errors[method] = deque(errors)

    async def _feed(self, **kwargs):
        self._id += 1
        start = len(self.session.calls)
        await self.dp.feed_update(self.bot, Update(update_id=self._id, **kwargs))
        return self.session.calls[start:]

    def _message(self, uid, chat_type="private", **kwargs):
        self._id += 1
        user = User(id=uid, is_bot=False, first_name="Ali", username="ali")
        return Message(message_id=self._id, date=1, chat=Chat(id=uid, type=chat_type), from_user=user, **kwargs)

    async def send(self, text=None, uid=1, **kwargs):
        return await self._feed(message=self._message(uid, text=text, **kwargs))

    async def pre_checkout(self, payload, amount, uid=1):
        query = PreCheckoutQuery(
            id="1", from_user=User(id=uid, is_bot=False, first_name="Ali", username="ali"),
            currency="XTR", total_amount=amount, invoice_payload=payload,
        )
        return (await self._feed(pre_checkout_query=query))[-1].ok

    async def press(self, data, uid=1, message=...):
        user = User(id=uid, is_bot=False, first_name="Ali", username="ali")
        message = self._message(uid, text="x") if message is ... else message
        return await self._feed(
            callback_query=CallbackQuery(id="1", from_user=user, chat_instance="1", data=data, message=message)
        )


_dispatcher = build_dispatcher()  # routerlar faqat bitta dispatcherga ulanadi


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await seed_database()
    kino_db = sqlite3.connect(":memory:")
    kino_db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, lang TEXT)")
    monkeypatch.setattr(kino_database, "db", kino_db)
    _dispatcher.storage.storage.clear()
    user_handlers._file_ids.clear()
    utils._active_users.clear()
    yield Client(_dispatcher)
    kino_db.close()
    await engine.dispose()


@pytest.fixture
def texts():
    """Javoblardagi barcha matn va tugmalarni bitta satrga yig'adi."""

    def collect(calls):
        parts = []
        for call in calls:
            parts += [getattr(call, "text", None) or "", getattr(call, "caption", None) or ""]
            markup = getattr(call, "reply_markup", None)
            for row in getattr(markup, "inline_keyboard", None) or []:
                parts += [f"{b.text}|{b.callback_data}" for b in row]
        return "\n".join(parts)

    return collect
