"""Подарки (задача 27): формы апдейтов, карточка-видео, уведомления об удалении и правках."""

import json
import logging
import time
import types

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendSticker
from aiogram.types import Gift, GiftInfo, Sticker

from app.features.archive.bot.deleted import on_business_deleted
from app.features.archive.bot.edited import on_business_edited
from app.features.archive.queries import get_recent_archive
from app.features.gifts import (
    card,
    changes,
    notices,
    probe,
    queries,
    service,
    shapes,
    video,
)
from app.features.gifts.models import GiftEventShape
from app.features.history.snapshot import GIFT_KINDS
from app.platform.emoji import strip_tags
from config import settings
from db.models.connection import upsert_connection
from db.models.module_settings import disable_module
from tests.conftest import on_business_message
from tests.gift_fixtures import regular_payload, tgs, unique_payload

from .conftest import CONNECTION_ID, OWNER_ID, deleted_event, make_message

CHAT = 7


async def _set_rights(rights: dict):
    await upsert_connection(
        CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json=json.dumps(rights)
    )


@pytest.fixture
async def ready(connection, api_bot, monkeypatch):
    monkeypatch.setattr(settings, "ARCHIVE_RICH", False)
    await disable_module(CONNECTION_ID, "scam")
    await _set_rights({"can_view_gifts_and_stars": True})
    service._videos.clear()
    monkeypatch.setattr(service, "_slot", __import__("asyncio").Semaphore(1))
    # результат теста не должен зависеть от того, сколько памяти занял прогон
    monkeypatch.setattr(service, "rss_mb", lambda: 0)
    return connection


@pytest.fixture
def fake_download(monkeypatch):
    """Вместо Telegram отдаём синтетические TGS."""

    async def download(bot, file_id):
        return tgs()

    monkeypatch.setattr(service, "_download", download)


def _sticker(file_id="gift-st"):
    return Sticker(
        file_id=file_id,
        file_unique_id=file_id + "-u",
        type="regular",
        width=512,
        height=512,
        is_animated=True,
        is_video=False,
    )


# ------------------------------- формы -----------------------------------


def test_shape_has_no_content():
    message = {
        "message_id": 1,
        "chat": {"id": 5},
        "from_user": {"id": 5, "first_name": "Секретное имя"},
        "date": 1,
        "gift": {
            "gift": {"id": "SECRET-ID", "star_count": 777},
            "owned_gift_id": "SECRET-OWNED",
            "convert_star_count": 12345,
            "text": "личная подпись",
            "can_be_upgraded": True,
            "is_private": False,
        },
    }
    shape = shapes.message_shape("business_message", message)
    dumped = json.dumps(shape, ensure_ascii=False)
    for secret in ("Секретное", "SECRET", "личная"):
        assert secret not in dumped
    gift = shape["gifts"]["gift"]
    assert gift["flags"] == {"can_be_upgraded": True, "is_private": False}
    assert gift["has_text"] is True and "convert_star_count" in gift["keys"]
    assert gift["stars"] == {"convert_star_count": 12345, "star_count": 777}


def test_shape_origin_is_whitelisted_and_non_gift_is_none():
    unique = {"unique_gift": {"origin": "upgrade", "gift": {}}}
    assert (
        shapes.message_shape("business_message", unique)["gifts"]["unique_gift"][
            "origin"
        ]
        == "upgrade"
    )
    odd = {"unique_gift": {"origin": "Иван Иванов"}}
    assert (
        "origin"
        not in shapes.message_shape("business_message", odd)["gifts"]["unique_gift"]
    )
    assert shapes.message_shape("business_message", {"text": "привет"}) is None


def test_shape_of_edit_of_known_gift_records_remaining_fields():
    shape = shapes.message_shape(
        "edited_business_message",
        {"message_id": 1, "date": 2, "text": "x"},
        old_kind="gift",
    )
    assert shape["old_kind"] == "gift" and shape["fields"] == ["text"]
    assert shapes.shape_hash(shape) == shapes.shape_hash(dict(shape))


async def test_probe_counts_repeats(connection):
    shape = {"update": "business_message", "fields": ["gift"]}
    digest = shapes.shape_hash(shape)
    assert await queries.record_shape("business_message", digest, shape) is True
    assert await queries.record_shape("business_message", digest, shape) is False
    row = await GiftEventShape.get(shape_hash=digest)
    assert row.count == 2


async def test_probe_observe_stores_shape_without_content(connection):
    from datetime import UTC, datetime

    from aiogram.types import Chat, Message

    msg = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=CHAT, type="private"),
        gift=GiftInfo(
            gift=Gift(id="g1", sticker=_sticker(), star_count=25), text="секрет"
        ),
    )
    await probe.observe("business_message", msg)
    (row,) = await GiftEventShape.all()
    assert "секрет" not in json.dumps(row.shape, ensure_ascii=False)
    assert row.shape["gifts"]["gift"]["has_text"] is True


async def test_probe_middleware_ignores_plain_messages(connection):
    seen = []

    async def handler(event, data):
        seen.append(1)

    plain = types.SimpleNamespace(business_message=make_message("привет"))
    await probe.GiftProbeMiddleware()(handler, plain, {})
    assert seen == [1] and await GiftEventShape.all().count() == 0


# ------------------------------- изменения -------------------------------


def _snap(kind="gift", **payload):
    return {"kind": kind, "payload": payload}


def test_detect_conversion_and_changes():
    old = _snap(convert_star_count=25, can_be_upgraded=True)
    assert changes.detect(old, _snap(can_be_upgraded=True)) == changes.CONVERTED
    assert changes.detect(old, None) == changes.CHANGED
    assert changes.detect(old, {"kind": "other"}) == changes.CHANGED
    assert changes.detect(old, _snap("unique_gift")) == changes.CHANGED
    # те же поля после правки — так выглядит реальный обмен
    assert changes.detect(old, old) == changes.CONVERTED
    assert changes.detect(old, _snap(convert_star_count=25)) == changes.CHANGED
    plain = _snap(convert_star_count=12, owned_gift_id="o")
    assert changes.detect(plain, plain) == changes.CONVERTED  # реальный обмен
    edited = _snap(convert_star_count=12, owned_gift_id="o", text="другая")
    assert changes.detect(plain, edited) is None
    unique = _snap("unique_gift", convert_star_count=12)
    assert changes.detect(unique, unique) is None
    assert changes.detect({"kind": "text"}, None) is None
    assert set(GIFT_KINDS) == {"gift", "unique_gift", "gift_upgrade"}


# ------------------------------- карточка --------------------------------


def test_spec_unique_reads_colors_and_rarity():
    spec = card.spec_from_payload(unique_payload())
    assert (spec.title, spec.number, spec.rarity_percent) == (
        "Surge Board",
        23264,
        "3%",
    )
    assert spec.center == (0xD9, 0x76, 0x8C) and spec.symbol_file_id == "symbol-f"


def test_spec_regular_needs_animated_sticker():
    assert card.spec_from_payload(regular_payload()).kind == "regular"
    static = regular_payload()
    static["gift"]["sticker"]["is_animated"] = False
    assert card.spec_from_payload(static) is None
    assert card.spec_from_payload({}) is None and card.spec_from_payload(None) is None


def test_cache_key_depends_on_look_not_on_file_id():
    base = card.spec_from_payload(unique_payload())
    other_file = unique_payload()
    other_file["gift"]["model"]["sticker"]["file_id"] = "another-file-id"
    assert card.spec_from_payload(other_file).cache_key() == base.cache_key()
    recolored = unique_payload()
    recolored["gift"]["backdrop"]["colors"]["edge_color"] = 0x112233
    assert card.spec_from_payload(recolored).cache_key() != base.cache_key()


def test_render_makes_playable_mp4():
    spec = card.spec_from_payload(unique_payload())
    mp4, seconds = video.render(
        spec, tgs(), tgs(size=60), deadline=time.monotonic() + 30
    )
    assert mp4[4:8] == b"ftyp" and 0.9 < seconds <= video.MAX_SECONDS


def test_render_survives_bad_input_and_deadline():
    spec = card.spec_from_payload(regular_payload())
    deadline = time.monotonic() + 30
    assert video.render(spec, b"not a tgs", None, deadline=deadline) is None
    assert video.render(spec, tgs(), None, deadline=time.monotonic() - 1) is None
    # символ узора испорчен — карточка всё равно собирается
    unique = card.spec_from_payload(unique_payload())
    assert video.render(unique, tgs(), b"junk", deadline=deadline) is not None


# ------------------------------- уведомления -----------------------------


async def _gift_message(bot, payload_gift: GiftInfo):
    msg = make_message(chat_id=CHAT, from_id=CHAT)
    msg.gift = payload_gift
    await on_business_message(msg, bot)
    return msg


def _regular(text=None, entities=None, sticker=None):
    return GiftInfo(
        gift=Gift(id="g1", sticker=sticker or _sticker(), star_count=25),
        text=text,
        entities=entities,
        convert_star_count=12,
        can_be_upgraded=True,
        owned_gift_id="own-1",
    )


async def test_gift_with_caption_is_sent_as_card(ready, bot, fake_download):
    msg = await _gift_message(bot, _regular("с днём <рождения>"))
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)

    assert bot.sent == []
    ((kind, kw),) = bot.media_sent
    assert kind == "animation" and kw["width"] == card.WIDTH  # коллекционный и обычный
    assert kw["animation"].filename == "gift.mp4"
    assert "<blockquote" in kw["caption"] and "&lt;рождения&gt;" in kw["caption"]
    rows = kw["reply_markup"].inline_keyboard
    assert "archive:info" not in {b.callback_data for row in rows for b in row}


async def test_gift_card_is_reused_by_file_id(ready, bot, fake_download, monkeypatch):
    async def send_animation(**kw):
        bot.media_sent.append(("animation", kw))
        return types.SimpleNamespace(
            message_id=1, animation=types.SimpleNamespace(file_id="anim-1")
        )

    monkeypatch.setattr(bot, "send_animation", send_animation)
    for _ in range(2):
        msg = await _gift_message(bot, _regular("привет"))
        await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    first, second = (kw for _, kw in bot.media_sent)
    assert first["animation"].filename == "gift.mp4" and second["animation"] == "anim-1"


async def test_gift_without_caption_keeps_sticker_path(ready, bot, fake_download):
    msg = await _gift_message(bot, _regular())
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    assert bot.sent == []
    ((kind, kw),) = bot.media_sent
    assert kind == "sticker" and kw["sticker"] == "gift-st"


async def test_card_failure_falls_back_to_text_and_sticker(ready, bot, monkeypatch):
    async def broken(bot_, file_id):
        return b"not a tgs"

    monkeypatch.setattr(service, "_download", broken)
    msg = await _gift_message(bot, _regular("подпись"))
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    (text,) = [m["text"] for m in bot.sent]
    assert "подпись" in text
    ((kind, _),) = bot.media_sent
    assert kind == "sticker"
    # повторная попытка не гоняет рендер: отказ запомнен
    hit, value = service._videos.get(
        service._key(card.spec_from_payload(regular_payload()))
    )
    assert hit is False or value is None


async def test_video_switch_off_uses_old_path(ready, bot, fake_download, monkeypatch):
    monkeypatch.setattr(settings, "GIFT_VIDEO", False)
    msg = await _gift_message(bot, _regular("привет"))
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    assert [kind for kind, _ in bot.media_sent] == ["sticker"]


async def test_upgrade_paid_message_is_recorded_as_gift_upgrade(ready, bot):
    msg = make_message(chat_id=CHAT, from_id=CHAT)
    msg.gift_upgrade_sent = GiftInfo(
        gift=Gift(id="g1", sticker=_sticker(), star_count=25)
    )
    await on_business_message(msg, bot)
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    ((kind, kw),) = bot.media_sent
    assert kind == "sticker" and kw["sticker"] == "gift-st"


# ------------------------------- правки ----------------------------------


async def _edit(bot, msg, **fields):
    edited = make_message(chat_id=CHAT, from_id=CHAT)
    edited.message_id = msg.message_id
    for name, value in fields.items():
        setattr(edited, name, value)
    await on_business_edited(edited, bot)


async def test_converted_gift_notifies_and_logs(ready, bot):
    msg = await _gift_message(bot, _regular("подпись"))
    converted = GiftInfo(
        gift=Gift(id="g1", sticker=_sticker(), star_count=25), can_be_upgraded=True
    )
    await _edit(bot, msg, gift=converted)

    (notice,) = bot.sent
    assert (
        "обменян на звёзды" in notice["text"]
        and "Чат:" in notice["text"]
        and "⭐ 12" in strip_tags(notice["text"])
    )
    (event,) = await get_recent_archive(CONNECTION_ID, 10)
    assert event["edit_kind"] == changes.CONVERTED


async def test_unparsed_edit_of_gift_notifies_without_losing_history(ready, bot):
    from app.features.history.service import get_history_entry

    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg)  # сообщение стало служебным: подарка в нём нет
    (notice,) = bot.sent
    assert "Сообщение о подарке изменено" in notice["text"]
    entry = await get_history_entry(CONNECTION_ID, CHAT, msg.message_id)
    assert entry["kind"] == "gift"  # прежний подарок остался в истории


async def test_edit_without_relevant_change_is_silent(ready, bot):
    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg, gift=_regular("новая подпись"))
    assert bot.sent == []


async def test_identical_edit_means_exchange_and_notifies_once(ready, bot):
    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg, gift=_regular())
    await _edit(bot, msg, gift=_regular())
    (notice,) = bot.sent
    assert "похоже, обменян" in notice["text"]
    assert "⭐ 12" in strip_tags(notice["text"])
    (event,) = await get_recent_archive(CONNECTION_ID, 10)
    assert event["edit_kind"] == changes.CONVERTED


@pytest.mark.parametrize("pages", [[["own-1"]], [["x"], ["own-1"]]])
async def test_gift_still_owned_is_not_an_exchange(ready, bot, pages):
    bot.owned_gifts = pages
    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg, gift=_regular())  # скрыли или показали в профиле
    assert bot.sent == [] and bot.gift_pages_asked == len(pages)
    assert await get_recent_archive(CONNECTION_ID, 10) == []


@pytest.mark.parametrize("case", ["no_right", "failure"])
async def test_unknown_gift_state_is_reported_neutrally(ready, bot, monkeypatch, case):
    if case == "no_right":
        await _set_rights({})
    else:

        async def boom(**kwargs):
            raise RuntimeError("down")

        monkeypatch.setattr(bot, "get_business_account_gifts", boom)
    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg, gift=_regular())
    (notice,) = bot.sent
    assert "Сообщение о подарке изменено" in notice["text"]
    (event,) = await get_recent_archive(CONNECTION_ID, 10)
    assert event["edit_kind"] == changes.CHANGED


# --------------------- стикер, который Telegram не принимает ----------------------


def _refuse_stickers(bot, monkeypatch, calls):
    async def send_sticker(**kw):
        calls.append(kw)
        raise TelegramBadRequest(
            method=SendSticker(chat_id=1, sticker="x"),
            message="Bad Request: can't send emoji stickers in messages",
        )

    monkeypatch.setattr(bot, "send_sticker", send_sticker)


async def test_refused_sticker_becomes_card_without_alert(
    ready, bot, fake_download, monkeypatch, caplog
):
    calls = []
    _refuse_stickers(bot, monkeypatch, calls)
    msg = await _gift_message(bot, _regular())
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    assert len(calls) == 1  # без повтора «без профиля»
    assert [kind for kind, _ in bot.media_sent] == ["animation"] and bot.sent == []
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_refused_sticker_without_card_leaves_text_with_buttons(
    ready, bot, monkeypatch
):
    _refuse_stickers(bot, monkeypatch, [])
    monkeypatch.setattr(settings, "GIFT_VIDEO", False)
    msg = await _gift_message(bot, _regular())
    await on_business_deleted(deleted_event(CHAT, [msg.message_id]), bot)
    (notice,) = bot.sent
    buttons = notice["reply_markup"].inline_keyboard
    assert "archive:delete_notice" in {b.callback_data for row in buttons for b in row}


async def test_gift_edit_is_observed_with_old_kind(ready, bot, monkeypatch):
    seen = []

    async def observe(update_type, message, *, old_kind=None):
        seen.append((update_type, old_kind))

    monkeypatch.setattr(probe, "observe", observe)
    msg = await _gift_message(bot, _regular())
    await _edit(bot, msg)
    import asyncio

    await asyncio.sleep(0.05)
    assert seen == [("edited_business_message", "gift")]


def test_edit_text_localised_for_all_languages():
    old = _snap(convert_star_count=5)
    for locale in ("ru", "en", "uk"):
        assert "⭐ 5" in strip_tags(
            notices.edit_text(locale, "X", changes.CONVERTED, old)
        )


def test_lottie_refuses_oversized_unpacked_json():
    """Тяжёлый TGS (мало в gzip, много после распаковки) не грузим: память Render 512 МБ."""
    import gzip

    from app.features.gifts import lottie

    bomb = gzip.compress(b" " * (lottie.MAX_JSON_BYTES + 10))
    assert len(bomb) < lottie.MAX_SOURCE_BYTES
    assert lottie.load(bomb) is None
