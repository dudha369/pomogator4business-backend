"""Общие фикстуры: база SQLite в памяти и фейковый бот.

Переменные окружения выставляются ДО импорта config/приложения — иначе
настройки возьмутся из реального окружения."""

import os
import types
from datetime import UTC, datetime

os.environ["BOT_TOKEN"] = "123456:TEST"
# по умолчанию SQLite в памяти; TEST_DB_URL позволяет прогнать тесты на Postgres
os.environ["DB_URL"] = os.environ.get("TEST_DB_URL", "sqlite://:memory:")
os.environ.setdefault("WEBHOOK_SECRET", "test-secret")
# жёсткое согласие выключено по умолчанию: тесты фич не проходят онбординг;
# включают его тесты согласия (`tests/test_consent.py`)
os.environ["CONSENT_GATE"] = "false"
# адрес мини-приложения из локального .env добавляет кнопки web_app; тесты, которым
# он нужен, задают его сами
os.environ["WEBAPP_URL"] = ""

import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetStickerSet
from tortoise import Tortoise

import bot_instance
from app.features.vault import service as vault
from app.platform.loader import load_commands
from app.platform.ttl_cache import clear_all
from config import TORTOISE_ORM
from db.models.connection import get_connection, upsert_connection
from tests import html_guard

bot_instance.setup_routes()
load_commands()


async def on_business_message(message, bot):
    """Прогоняет сообщение через настоящую цепочку middleware бизнес-сообщений."""
    from app.platform.telegram.pipeline import router

    return await router.propagate_event("business_message", message, bot=bot)


# 32 нулевых байта в base64url: только для тестов
TEST_MASTER_KEYS = "1:" + "A" * 43
OWNER_ID = 42
CONNECTION_ID = "conn-1"
NOW = 1_800_000_000


@pytest_asyncio.fixture
async def database():
    on_postgres = not os.environ["DB_URL"].startswith("sqlite")
    await Tortoise.init(config=TORTOISE_ORM)
    if on_postgres:
        # чистая схема для каждого теста (БД для тестов должна существовать заранее)
        await Tortoise.get_connection("default").execute_script(
            "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
        )
    await Tortoise.generate_schemas()
    clear_all()  # кэш настроек не должен переживать пересозданную БД
    # TEST_VAULT=1 прогоняет ВЕСЬ набор с включённым шифрованием содержимого
    vault.configure(TEST_MASTER_KEYS if os.environ.get("TEST_VAULT") else "")
    yield
    vault.configure("")
    clear_all()
    await Tortoise.close_connections()


@pytest.fixture
def clock_file(tmp_path, monkeypatch):
    """Пустой `emoji_ids.json` во временной папке вместо файла из репозитория."""
    from app.features.emoji_clock import ids

    path = tmp_path / "emoji_ids.json"
    path.write_text('{"version": 1, "styles": {}}', encoding="utf-8")
    monkeypatch.setattr(ids, "PATH", path)
    ids.load.cache_clear()
    yield path
    ids.load.cache_clear()


@pytest_asyncio.fixture
async def connection(database):
    await upsert_connection(CONNECTION_ID, OWNER_ID, OWNER_ID, True)
    return await get_connection(CONNECTION_ID)


class FakeBot:
    """Записывает вызовы Bot API, которыми пользуется код бота."""

    def __init__(self):
        self.html_problems = []  # нарушения parse_mode (см. tests/html_guard.py)
        self.sent = []  # send_message
        self.edited = []  # edit_message_text
        self.deleted = []  # delete_business_messages
        self.messages_deleted = []  # delete_message (удаление своих уведомлений)
        self.reads = []  # read_business_message
        self.documents = []  # send_document
        self.media_sent = []  # send_photo/video/... (повторная отправка удалённого медиа)
        self.rich_sent = []  # send_rich_message
        self.album_sent = []  # send_media_group
        self.custom_emoji = {}  # id -> стикер для get_custom_emoji_stickers
        self.emoji_calls = []  # списки id, о которых спрашивали Telegram
        self.sticker_sets = {}  # имя набора -> список стикеров для get_sticker_set
        self.set_calls = []  # имена наборов, о которых спрашивали Telegram
        self.owned_gifts = [[]]  # страницы get_business_account_gifts: id подарков
        self.gift_pages_asked = 0
        self._next_id = 1000

    async def send_rich_message(self, **kwargs):
        self.rich_sent.append(kwargs)
        self._next_id += 1
        return types.SimpleNamespace(message_id=self._next_id)

    async def send_media_group(self, **kwargs):
        self.album_sent.append(kwargs)
        return []

    def _check(self, method, kwargs):
        self.html_problems += html_guard.problems(method, kwargs)

    async def send_message(self, **kwargs):
        self._check("send_message", kwargs)
        self.sent.append(kwargs)
        self._next_id += 1
        return types.SimpleNamespace(message_id=self._next_id)

    async def edit_message_text(self, **kwargs):
        self._check("edit_message_text", kwargs)
        self.edited.append(kwargs)

    async def delete_business_messages(self, **kwargs):
        self.deleted.append(kwargs)

    async def delete_message(self, **kwargs):
        self.messages_deleted.append(kwargs)

    async def read_business_message(self, **kwargs):
        self.reads.append(kwargs)

    async def send_document(self, **kwargs):
        self._check("send_document", kwargs)
        self.documents.append(kwargs)

    async def get_business_account_gifts(
        self, business_connection_id, offset="", limit=100
    ):
        page = int(offset or 0)
        self.gift_pages_asked += 1
        more = page + 1 < len(self.owned_gifts)
        return types.SimpleNamespace(
            gifts=[
                types.SimpleNamespace(owned_gift_id=i) for i in self.owned_gifts[page]
            ],
            next_offset=str(page + 1) if more else None,
        )

    async def get_custom_emoji_stickers(self, custom_emoji_ids):
        self.emoji_calls.append(list(custom_emoji_ids))
        return [
            self.custom_emoji[i] for i in custom_emoji_ids if i in self.custom_emoji
        ]

    async def get_sticker_set(self, name):
        self.set_calls.append(name)
        if name not in self.sticker_sets:
            raise TelegramBadRequest(
                method=GetStickerSet(name=name), message="STICKERSET_INVALID"
            )
        return types.SimpleNamespace(name=name, stickers=self.sticker_sets[name])

    # --- скачивание файлов и повторная отправка медиа ---
    async def get_file(self, file_id):
        return types.SimpleNamespace(file_path=f"files/{file_id}")

    async def download_file(self, file_path, destination=None, **kwargs):
        import io

        data = b"bytes:" + file_path.encode()
        if destination is None:
            return io.BytesIO(data)
        destination.write(data)  # как aiogram: пишет в переданный приёмник
        destination.seek(0)

    async def _send_media(self, kind, **kwargs):
        self._check(f"send_{kind}", kwargs)
        self.media_sent.append((kind, kwargs))
        return types.SimpleNamespace(message_id=1)

    async def send_photo(self, **kw):
        return await self._send_media("photo", **kw)

    async def send_video(self, **kw):
        return await self._send_media("video", **kw)

    async def send_voice(self, **kw):
        return await self._send_media("voice", **kw)

    async def send_video_note(self, **kw):
        return await self._send_media("video_note", **kw)

    async def send_animation(self, **kw):
        return await self._send_media("animation", **kw)

    async def send_audio(self, **kw):
        return await self._send_media("audio", **kw)

    async def send_sticker(self, **kw):
        return await self._send_media("sticker", **kw)

    async def send_location(self, **kw):
        return await self._send_media("location", **kw)

    async def send_venue(self, **kw):
        return await self._send_media("venue", **kw)

    async def send_contact(self, **kw):
        return await self._send_media("contact", **kw)

    async def get_me(self):
        return types.SimpleNamespace(id=1, username="testbot")

    # имена для get_chat: {id: (full_name, username)}; нет в словаре — Telegram «не знает» чат
    chat_names = None
    get_chat_calls = 0

    async def get_chat(self, chat_id):
        self.get_chat_calls += 1
        if self.chat_names is not None:
            if chat_id not in self.chat_names:
                raise RuntimeError("chat not found")
            name, username = self.chat_names[chat_id]
            return types.SimpleNamespace(full_name=name, username=username)
        return types.SimpleNamespace(full_name=f"Chat {chat_id}", username=None)


@pytest.fixture(autouse=True)
def fresh_security_state():
    """Ограничитель частоты и буфер сигналов живут в памяти процесса: между тестами сбрасываем."""
    from app.features.security import limiter, signals

    limiter.reset()
    signals._buffer.clear()
    yield
    limiter.reset()
    signals._buffer.clear()


@pytest.fixture(autouse=True)
def no_memory_guard(monkeypatch):
    """Карточка подарка не должна пропадать из-за памяти самого прогона тестов.

    Тест самой защиты подменяет rss_mb заново."""
    monkeypatch.setattr("app.features.gifts.service.rss_mb", lambda: 0)


@pytest.fixture(autouse=True)
def alerts_bot(monkeypatch):
    """Предупреждения владельцу уходят в FakeBot, а не в настоящий Telegram."""
    fake = FakeBot()
    monkeypatch.setattr("app.features.alerts.bot._main_bot", lambda: fake)
    return fake


@pytest.fixture
def bot():
    fake = FakeBot()
    yield fake
    # все тесты с ботом заодно проверяют parse_mode у исходящих текстов
    assert not fake.html_problems, "\n".join(fake.html_problems)


_counter = {"n": 0}


def make_message(
    text=None,
    chat_id=7,
    from_id=7,
    *,
    caption=None,
    ts=NOW,
    connection_id=CONNECTION_ID,
    is_bot=False,
    chat_type="private",
    reply_to=None,
    first_name="Аня",
    photo=None,
    video=None,
    voice=None,
    video_note=None,
    animation=None,
    audio=None,
    document=None,
    sticker=None,
):
    """Минимальное похожее на aiogram Message сообщение (без медиа)."""
    _counter["n"] += 1
    return types.SimpleNamespace(
        message_id=_counter["n"],
        business_connection_id=connection_id,
        text=text,
        caption=caption,
        chat=types.SimpleNamespace(
            id=chat_id, type=chat_type, first_name=first_name, full_name=first_name
        ),
        from_user=types.SimpleNamespace(
            id=from_id,
            first_name=first_name,
            last_name=None,
            full_name=first_name,
            username=None,
            language_code="ru",
            is_premium=None,
            is_bot=is_bot,
        ),
        date=datetime.fromtimestamp(ts, UTC),
        photo=photo,
        video=video,
        voice=voice,
        video_note=video_note,
        animation=animation,
        audio=audio,
        document=document,
        sticker=sticker,
        reply_to_message=reply_to,
    )


# ------------------------------- API ----------------------------------------

import hashlib  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
import urllib.parse  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.platform.api import setup_routers  # noqa: E402
from config import settings  # noqa: E402


def init_data_headers(user_id=OWNER_ID):
    """Заголовок авторизации мини-приложения с валидной подписью initData."""
    data = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": user_id, "first_name": "Owner"}),
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(
        b"WebAppData", settings.BOT_TOKEN.encode(), hashlib.sha256
    ).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data": urllib.parse.urlencode(data)}


@pytest_asyncio.fixture
async def client(connection):
    app = FastAPI()
    app.include_router(setup_routers(), prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        c.owner = init_data_headers()
        yield c


@pytest.fixture
def api_bot(monkeypatch, bot):
    """Подменяет глобальный bot из bot_instance (его используют API-хендлеры)."""
    import bot_instance

    for name in (
        "send_message",
        "read_business_message",
        "send_document",
        "get_chat",
        "get_me",
        "get_file",
        "download_file",
        "get_custom_emoji_stickers",
        "get_sticker_set",
    ):
        monkeypatch.setattr(bot_instance.bot, name, getattr(bot, name))
    return bot


def tg_file(file_id="f1", size=1000, **extra):
    """Объект «файл Telegram» (photo/video/voice/...): id и размер."""
    return types.SimpleNamespace(file_id=file_id, file_size=size, **extra)


def deleted_event(chat_id, message_ids, connection_id=CONNECTION_ID):
    return types.SimpleNamespace(
        business_connection_id=connection_id,
        chat=types.SimpleNamespace(id=chat_id, full_name="Аня", username=None),
        message_ids=message_ids,
    )
