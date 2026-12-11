"""Спасение исчезающего медиа (Баги D): диагностика, решения, отправка владельцу."""

import logging

import pytest

from app.features.archive.prefs import update_prefs
from app.features.history import rescue
from app.features.history.service import get_history_entry, save_history
from config import settings
from db.models.module_settings import disable_module
from tests.conftest import on_business_message

from .conftest import CONNECTION_ID, OWNER_ID, make_message, tg_file

CHAT = 7


@pytest.fixture
async def ready(connection, api_bot, monkeypatch):
    monkeypatch.setattr(settings, "ARCHIVE_RICH", True)
    await disable_module(CONNECTION_ID, "scam")
    return connection


def secret(name="secret"):
    return make_message(
        caption="секрет", photo=[tg_file(name)], chat_id=CHAT, from_id=CHAT
    )


def reply(replied):
    return make_message("ага", chat_id=CHAT, from_id=OWNER_ID, reply_to=replied)


async def test_rescued_media_is_sent_to_owner_once(ready, bot):
    replied = secret()
    await on_business_message(reply(replied), bot)

    ((kind, kw),) = bot.media_sent
    assert kind == "photo" and kw["chat_id"] == OWNER_ID
    assert "секрет" in kw["caption"] and "Сохранено исчезающее фото" in kw["caption"]
    assert "Подпись сохранена вместе с медиа" in kw["caption"]

    await on_business_message(reply(replied), bot)  # повторный ответ
    assert len(bot.media_sent) == 1


async def test_setting_off_saves_bytes_but_sends_nothing(ready, bot):
    await update_prefs(CONNECTION_ID, {"rescue_media": False})
    replied = secret()
    await on_business_message(reply(replied), bot)

    assert bot.media_sent == []
    entry = await get_history_entry(CONNECTION_ID, CHAT, replied.message_id)
    assert entry["media_data"] == b"bytes:files/secret"


async def test_own_message_is_not_rescued(ready, bot):
    own = make_message(
        caption="моё", photo=[tg_file("mine")], chat_id=CHAT, from_id=OWNER_ID
    )
    await on_business_message(reply(own), bot)
    assert bot.media_sent == []
    assert await get_history_entry(CONNECTION_ID, CHAT, own.message_id) is None


async def test_regular_media_seen_as_update_is_not_vanishing(ready, bot):
    original = secret("regular")
    await on_business_message(original, bot)
    await on_business_message(reply(original), bot)
    assert bot.media_sent == []


async def test_empty_stub_row_is_still_rescued(ready, bot):
    replied = secret("stubbed")
    await save_history(
        CONNECTION_ID,
        CHAT,
        replied.message_id,
        False,
        None,
        1,
        snapshot={"kind": "other"},
    )
    await on_business_message(reply(replied), bot)

    ((kind, _),) = bot.media_sent
    assert kind == "photo"
    entry = await get_history_entry(CONNECTION_ID, CHAT, replied.message_id)
    assert entry["media_data"] == b"bytes:files/stubbed"


async def test_module_off_does_nothing(ready, bot):
    await disable_module(CONNECTION_ID, "archive")
    await on_business_message(reply(secret()), bot)
    assert bot.media_sent == []


async def test_diagnostics_log_has_no_content(ready, bot, caplog):
    caplog.set_level(logging.INFO, logger="bot.history")
    await on_business_message(reply(secret()), bot)

    line = next(r.getMessage() for r in caplog.records if "rescue:" in r.getMessage())
    assert "decision=new" in line and "media=['photo']" in line
    assert "секрет" not in line and "secret" not in line


async def test_notifier_failure_goes_to_error_log_and_chain_continues(
    ready, bot, caplog, monkeypatch
):
    async def broken(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(rescue, "_notifier", broken)
    replied = secret()
    await on_business_message(reply(replied), bot)

    assert any(r.levelno == logging.ERROR and r.exc_info for r in caplog.records)
    # файл сохранён, цепочка дошла до записи самого ответа
    assert (await get_history_entry(CONNECTION_ID, CHAT, replied.message_id))[
        "media_data"
    ]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"enabled": False}, rescue.OFF),
        ({"author_is_owner": True}, rescue.OWN),
        ({"has_media": False}, rescue.NO_MEDIA),
        ({"entry": None}, rescue.NEW),
        ({"entry": {"kind": "other"}}, rescue.STUB),
        ({"entry": {"kind": "photo", "file_id": "x"}}, rescue.KNOWN),
        (
            {"entry": {"media_data": b"1", "file_unique_id": "u"}, "unique_id": "u"},
            rescue.DUPLICATE,
        ),
        (
            {
                "entry": {"media_data": b"1", "file_unique_id": "old"},
                "unique_id": "new",
            },
            rescue.NEW,
        ),
    ],
)
def test_decide(kwargs, expected):
    base = {
        "enabled": True,
        "author_is_owner": False,
        "has_media": True,
        "entry": None,
        "unique_id": "u",
    }
    assert rescue.decide(**{**base, **kwargs}) == expected
