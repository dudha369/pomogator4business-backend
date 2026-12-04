"""Живая сверка бизнес-подключения (Баги D): таблица следует за ответом Telegram."""

import logging
import types

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import GetBusinessConnection

from app.features.admin import gate
from app.features.connection import live
from app.features.menu import service
from db.models.connection import Connection, upsert_connection
from tests.conftest import on_business_message

from .conftest import CONNECTION_ID, OWNER_ID, make_message

RIGHTS = {"can_read_messages": True, "can_reply": True}


def answer(*, enabled=True, rights=None, connection_id=CONNECTION_ID):
    return types.SimpleNamespace(
        id=connection_id,
        user=types.SimpleNamespace(id=OWNER_ID, full_name="Я", username="me"),
        user_chat_id=OWNER_ID,
        is_enabled=enabled,
        rights=types.SimpleNamespace(model_dump=lambda mode: rights or RIGHTS),
    )


class LiveBot:
    def __init__(self, result):
        self.result = result  # ответ или исключение
        self.calls = []

    async def get_business_connection(self, business_connection_id):
        self.calls.append(business_connection_id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def bad_request(text):
    return TelegramBadRequest(
        method=GetBusinessConnection(business_connection_id="x"), message=text
    )


@pytest.fixture(autouse=True)
def fresh_cache():
    live._checked.clear()


async def row():
    return await Connection.get(connection_id=CONNECTION_ID).values()


async def test_disabled_in_telegram_updates_table_and_menu(connection):
    bot = LiveBot(answer(enabled=False))
    await service.refresh_business(bot, OWNER_ID, force=True)

    assert not (await row())["is_enabled"]
    status = await service.business_status(OWNER_ID)
    assert status.state == service.State.problem and status.disabled


async def test_changed_rights_are_stored(connection):
    new = {"can_read_messages": True, "can_reply": False}
    await live.verify(LiveBot(answer(rights=new)), await row())
    assert (await service.business_status(OWNER_ID)).missing == ("can_reply",)


async def test_invalid_connection_error_marks_disabled(connection):
    bot = LiveBot(bad_request("Bad Request: BUSINESS_CONNECTION_INVALID"))
    assert await live.verify(bot, await row()) == live.GONE
    assert not (await row())["is_enabled"]


async def test_unknown_bad_request_changes_nothing_and_is_logged(connection, caplog):
    bot = LiveBot(bad_request("Bad Request: something new"))
    assert await live.verify(bot, await row()) == live.UNKNOWN
    assert (await row())["is_enabled"]
    assert any(r.levelno == logging.ERROR and r.exc_info for r in caplog.records)


async def test_network_error_changes_nothing_and_is_not_an_error(connection, caplog):
    bot = LiveBot(
        TelegramNetworkError(GetBusinessConnection(business_connection_id="x"), "net")
    )
    assert await live.verify(bot, await row()) == live.UNKNOWN
    assert (await row())["is_enabled"]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_menu_check_is_cached_but_forced_check_is_not(connection):
    bot = LiveBot(answer())
    await service.refresh_business(bot, OWNER_ID)
    await service.refresh_business(bot, OWNER_ID)
    assert len(bot.calls) == 1
    await service.refresh_business(bot, OWNER_ID, force=True)
    assert len(bot.calls) == 2


async def test_failed_check_does_not_freeze_the_cache(connection):
    bot = LiveBot(
        TelegramNetworkError(GetBusinessConnection(business_connection_id="x"), "net")
    )
    await service.refresh_business(bot, OWNER_ID)
    await service.refresh_business(bot, OWNER_ID)
    assert len(bot.calls) == 2


async def test_reconcile_checks_only_enabled_and_skips_paused(connection, monkeypatch):
    await upsert_connection("off-1", 7, 7, False)
    await upsert_connection("paused-1", 8, 8, True)

    async def paused(owner_id):
        return owner_id == 8

    monkeypatch.setattr(gate, "paused", paused)
    monkeypatch.setattr(live, "STARTUP_PACE", 0)
    bot = LiveBot(answer(enabled=False))

    counts = await live.reconcile_all(bot, delay=0)

    assert bot.calls == [CONNECTION_ID]
    assert counts[live.DISABLED] == 1
    assert not (await row())["is_enabled"]


async def test_message_hot_path_never_calls_telegram(connection, bot, monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("getBusinessConnection в горячем пути")

    monkeypatch.setattr(live, "verify", forbidden)
    await on_business_message(make_message("привет", chat_id=7, from_id=7), bot)


async def test_first_check_is_not_skipped_on_freshly_booted_machine(
    connection, monkeypatch
):
    """`time.monotonic()` у свежего процесса/машины меньше окна кэша: непроверенное
    подключение не должно считаться «недавно проверенным» (раньше `.get(id, 0)`)."""
    monkeypatch.setattr(live.time, "monotonic", lambda: 5.0)
    bot = LiveBot(answer(enabled=True))
    assert await live.verify_cached(bot, await row()) == live.ENABLED
    assert len(bot.calls) == 1
    assert await live.verify_cached(bot, await row()) is None  # теперь кэш действует
