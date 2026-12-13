"""Реестр эмодзи (задача 40): метки, кнопки, запасной вариант и отсутствие «сырых» id."""

import ast
import re
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, SendMessage
from aiogram.types import InlineKeyboardButton

from app.platform import emoji
from app.platform.i18n import _PLAIN_KEYS, LOCALES
from app.platform.telegram.buttons import button
from app.platform.telegram.emoji_middleware import EmojiMiddleware

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_ID_FILES = {"app/platform/emoji.py", "app/platform/ui_stickers.py"}
# Прямое создание кнопок: клетки игр, кнопки из рассылки владельца и помощники панелей,
# где иконку даёт эмодзи в подписи
DIRECT_BUTTONS = (
    "app/features/games/",
    "app/features/broadcast/render.py",
    "app/features/admin/screens.py",
    "app/features/security/screens.py",
    "app/platform/telegram/buttons.py",
)
# Эмодзи, которых нет в паках: остаются обычными, пока не будет замены
NO_PREMIUM = set("😔🔴🟢🟠🔵⚪⚫👋🎉🏆🛡🔢💣🏓🎧🖥🙈🎲🎮🏙⬆⬇🎪💥⬜🚩🪨✂📄🤝🔠🇷🇺🇬🇧🇦⚡")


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


def test_buttons_are_built_only_through_helper():
    direct = [
        f"{p.relative_to(ROOT)}:{node.lineno}"
        for p in _sources("app", "commands")
        if not p.relative_to(ROOT).as_posix().startswith(DIRECT_BUTTONS)
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) in {"InlineKeyboardButton", "KeyboardButton"}
    ]
    assert direct == []


@pytest.mark.parametrize("lang", list(LOCALES))
def test_message_templates_have_no_plain_emoji(lang):
    pictograph = re.compile("[\U0001f000-\U0001faff\u2300-\u23ff\u2600-\u27bf]")
    left = {
        key: found
        for key, value in LOCALES[lang].items()
        if not _PLAIN_KEYS.search(key)
        if (found := set(pictograph.findall(emoji._SKIP.sub("", value))) - NO_PREMIUM)
    }
    assert left == {}


def test_premium_skips_tags_and_code():
    text = emoji.premium(f"⚠️ {emoji.E.ok.html} <code>✅</code>")
    assert text == f"{emoji.E.warning.html} {emoji.E.ok.html} <code>✅</code>"


async def test_tags_only_where_telegram_renders_them():
    sent = []

    async def make_request(bot, method):
        sent.append(method)

    tag = emoji.E.ok.html
    for method in (
        SendMessage(chat_id=1, text=f"{tag} Готово"),
        SendMessage(chat_id=1, text=f"{tag} a < b"),
        AnswerCallbackQuery(callback_query_id="1", text=f"{tag} Готово"),
    ):
        await EmojiMiddleware()(make_request, None, method)

    html, unsafe, toast = sent
    assert (html.parse_mode, html.text) == ("html", f"{tag} Готово")
    assert unsafe.text == "✅ a < b"
    assert toast.text == "✅ Готово"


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
