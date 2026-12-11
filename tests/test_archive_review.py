"""Пересмотр архива (задача 39): заголовки спасения, обрезка с форматированием,
единый шаблон правок, гонка счётчика лимитов."""

import asyncio

import pytest

from app.features.archive import service
from app.features.archive.bot import send_classic
from app.features.archive.locales.archive import EN, RU, UK
from app.features.archive.render.classic import build_notice
from app.features.limits.queries import consume, get_used
from app.platform.i18n import t

SENDER = {"id": 7, "name": "Аня", "username": None}


def snap(kind, **extra):
    return {
        "kind": kind,
        "text": "",
        "entities": None,
        "file_id": "f1",
        "payload": {},
        "forward": None,
        **extra,
    }


def test_locales_have_identical_keys():
    assert set(RU) == set(EN) == set(UK)


@pytest.mark.parametrize("lang", [RU, EN, UK])
def test_every_rescued_kind_has_header_and_banner(lang):
    for kind in service.RESCUED_KINDS | {"other"}:
        assert f"archive.rescued.{kind}" in lang
    for kind in ("video_note", "sticker"):
        assert service.rescued_banner_key(kind) in lang
    assert service.rescued_banner_key("location") in lang  # общий запасной


def test_rescued_header_is_chosen_by_kind_with_fallback():
    assert service.rescued_header_key("photo") == "archive.rescued.photo"
    assert service.rescued_header_key("poll") == "archive.rescued.other"
    assert service.rescued_header_key(None) == "archive.rescued.other"
    voice = t("archive.rescued.voice", "ru", mention="X")
    note = t("archive.rescued.video_note", "ru", mention="X")
    assert "голосовое сообщение" in voice and "видеосообщение" in note


def test_caption_is_mentioned_separately_when_present():
    notice = build_notice(
        "ru",
        "X",
        snap("photo", text="привет"),
        limit=1024,
        header_key="archive.rescued.photo",
        caption_label_key="archive.rescued.caption",
    )
    assert "Сохранено исчезающее фото" in notice
    assert "Подпись сохранена вместе с медиа" in notice and "привет" in notice
    bare = build_notice(
        "ru",
        "X",
        snap("photo"),
        limit=1024,
        header_key="archive.rescued.photo",
        caption_label_key="archive.rescued.caption",
    )
    assert "Подпись" not in bare


def test_long_text_keeps_formatting_when_clipped():
    text = "а" * 500
    bold = [{"type": "bold", "offset": 0, "length": 500}]
    notice = build_notice("ru", "X", snap("photo", text=text, entities=bold), limit=200)
    assert "<b>" in notice and "…</blockquote>" in notice


async def test_rescued_round_video_gets_rescue_banner_not_deleted(bot):
    s = snap("video_note")
    await send_classic.deleted(
        bot,
        42,
        "ru",
        "X",
        SENDER,
        s,
        None,
        service.rescued_header_key("video_note"),
        False,
        rescued=True,
    )
    ((kind, kw),) = bot.media_sent
    first = kw["reply_markup"].inline_keyboard[0][0]
    assert "видеосообщение" in first.text and "удалено" not in first.text
    assert first.callback_data == "archive:info:rescued"


async def test_deleted_round_video_keeps_deleted_banner(bot):
    s = snap("video_note")
    await send_classic.deleted(
        bot, 42, "ru", "X", SENDER, s, None, "archive.deleted_header", False
    )
    ((_, kw),) = bot.media_sent
    first = kw["reply_markup"].inline_keyboard[0][0]
    assert "удалено" in first.text and first.callback_data == "archive:info"


async def test_classic_edit_uses_one_template_in_every_language(bot):
    old, new = snap("text", text="a"), snap("text", text="b")
    await send_classic.edited_text(bot, 42, "en", "X", "text", old, new, None)
    html = bot.sent[-1]["text"]
    assert "Was:" in html and "Now:" in html and "Before" not in html


async def test_concurrent_first_consumes_do_not_lose_calls(database):
    results = await asyncio.gather(*(consume(1, "m", 100, 1, 50) for _ in range(10)))
    assert all(results) and await get_used(1, "m", 100) == 10


async def test_consume_still_denies_when_full(database):
    assert await consume(1, "m", 100, 3, 3) is True
    assert await consume(1, "m", 100, 1, 3) is False
    assert await get_used(1, "m", 100) == 3
