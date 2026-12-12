"""Реестр эмодзи (задача 40): метки, кнопки, запасной вариант и отсутствие «сырых» id."""

import ast
import re
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import InlineKeyboardButton

from app.platform import emoji
from app.platform.i18n import LOCALES
from app.platform.telegram.buttons import button
from app.platform.telegram.emoji_middleware import EmojiMiddleware

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_ID_FILES = {"app/platform/emoji.py", "app/platform/ui_stickers.py"}
# Где кнопки уже переведены на реестр; список растёт по этапам задачи 40
MIGRATED = ("app/features/menu", "app/features/userbot/bot.py")


def _sources(*parts: str):
    for part in parts:
        path = ROOT / part
        yield from [path] if path.is_file() else path.rglob("*.py")


def test_no_raw_emoji_ids_outside_registry():
    raw = [
        str(p.relative_to(ROOT))
        for p in _sources("app", "commands")
        if p.relative_to(ROOT).as_posix() not in ALLOWED_ID_FILES
        and re.search(r"(?<!\d)[5]\d{18}(?!\d)", p.read_text(encoding="utf-8"))
    ]
    assert raw == []


def test_migrated_files_build_buttons_only_through_helper():
    direct = [
        f"{p.relative_to(ROOT)}:{node.lineno}"
        for p in _sources(*MIGRATED)
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) in {"InlineKeyboardButton", "KeyboardButton"}
    ]
    assert direct == []


def test_locale_tokens_are_expanded_and_known():
    for strings in LOCALES.values():
        assert not [k for k, v in strings.items() if "[[" in v]
    with pytest.raises(KeyError):
        emoji.expand("[[no_such_emoji]]")


def test_emoji_names_are_unique():
    # повторное имя в классе молча заменило бы первое
    tree = ast.parse((ROOT / "app/platform/emoji.py").read_text(encoding="utf-8"))
    body = next(n.body for n in tree.body if getattr(n, "name", "") == "E")
    names = [n.targets[0].id for n in body if isinstance(n, ast.Assign)]
    assert len(names) == len(set(names)) == len(emoji.REGISTRY)


def test_tags_strip_back_to_fallback_char():
    assert emoji.strip_tags(emoji.E.trash.html + " x") == "🗑 x"


async def test_fallback_retries_without_premium_emoji():
    sent = []

    async def make_request(bot, method):
        sent.append(method)
        if len(sent) == 1:
            raise TelegramBadRequest(method=method, message="DOCUMENT_INVALID")
        return "ok"

    keyboard = {"inline_keyboard": [[button("Да", "ok", callback_data="x")]]}
    method = SendMessage(chat_id=1, text=emoji.E.ok.html, reply_markup=keyboard)

    assert await EmojiMiddleware()(make_request, None, method) == "ok"
    assert sent[1].text == "✅"
    assert sent[1].reply_markup.inline_keyboard[0][0].icon_custom_emoji_id is None


async def test_fallback_ignores_unrelated_errors():
    async def make_request(bot, method):
        raise TelegramBadRequest(method=method, message="message is not modified")

    method = SendMessage(chat_id=1, text=emoji.E.ok.html)
    with pytest.raises(TelegramBadRequest):
        await EmojiMiddleware()(make_request, None, method)


async def test_label_emoji_becomes_icon_on_the_wire():
    sent = []

    async def make_request(bot, method):
        sent.append(method)

    keyboard = {
        "inline_keyboard": [
            [
                InlineKeyboardButton(text="⛔ Бан", callback_data="a"),
                InlineKeyboardButton(text="🗑", callback_data="b"),
                button("📄 Документы", "docs", callback_data="c"),
            ]
        ]
    }
    await EmojiMiddleware()(
        make_request, None, SendMessage(chat_id=1, text="x", reply_markup=keyboard)
    )

    ban, trash, docs = sent[0].reply_markup.inline_keyboard[0]
    assert (ban.text, ban.icon_custom_emoji_id) == ("Бан", emoji.E.stop.id)
    assert (trash.text, trash.icon_custom_emoji_id) == ("\u200b", emoji.E.trash.id)
    assert (docs.text, docs.icon_custom_emoji_id) == ("Документы", emoji.E.docs.id)


def test_every_label_emoji_maps_to_registry():
    assert set(emoji.ICON_BY_CHAR.values()) <= set(emoji.REGISTRY)


@pytest.mark.parametrize("lang", list(LOCALES))
def test_admin_button_labels_leave_no_emoji_in_text(lang):
    prefixes = (
        "adm.btn.",
        "adm.o.btn.",
        "adm.test.btn.",
        "bc.btn.",
        "bc.go.",
        "sec.btn.",
    )
    left = {
        key: emoji.split_label(value)[0]
        for key, value in LOCALES[lang].items()
        if key.startswith(prefixes)
        and re.match(
            "[\U0001f000-\U0001faff\u2190-\u27bf]", emoji.split_label(value)[0]
        )
    }
    assert left == {}
