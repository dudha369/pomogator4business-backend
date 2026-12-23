"""Подписи кнопок помещаются на телефоне, значок «Назад» — анимированный TGS."""

import gzip
import json

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.features.admin import rich
from app.features.menu import keyboards, screens_settings
from app.features.menu.screens import Ctx
from app.platform.emoji import E
from app.platform.i18n import LOCALES
from app.platform.telegram.emoji_middleware import fit_rows
from scripts.build_emoji_pack import ICONS


def _rows(*rows: list[str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data="x") for text in row]
            for row in rows
        ]
    )


@pytest.mark.parametrize(
    ("row", "sizes"),
    [
        (["Русский", "Kyiv UTC+2"], [2]),
        (["Русский", "Buenos Aires UTC-3"], [1, 1]),
        (["Архив диалогов", "Мини-приложение"], [2]),
        (["1", "2", "3"], [3]),
        (["Да", "Нет", "Очень длинный ответ"], [2, 1]),
        (["Одна очень длинная подпись"], [1]),
    ],
)
def test_long_labels_get_their_own_row(row, sizes):
    assert [len(r) for r in fit_rows(_rows(row)).inline_keyboard] == sizes


@pytest.mark.parametrize("lang", list(LOCALES))
def test_menu_labels_fit_a_full_row(lang):
    long = {
        key: value
        for key, value in LOCALES[lang].items()
        if key.startswith(("menu.btn.", "menu.ar.")) and not key.endswith("title")
        if "{" not in value and len(value) > 30
    }
    assert long == {}


def test_back_icon_is_animated_tgs():
    data = json.loads(gzip.decompress(ICONS["back"][0]))
    assert (data["w"], data["h"], data["fr"], data["op"]) == (512, 512, 60, 180)
    assert data["layers"][0]["ks"]["p"]["a"] == 1


def _datas(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_current_language_is_highlighted():
    rows = keyboards.language_rows("uk", "m:sl")
    assert [row[0].style for row in rows] == [None, None, "success"]
    assert rows[0][0].text == "Русский"
    assert rows[0][0].icon_custom_emoji_id == E.flag_ru.id


def test_docs_back_returns_to_the_screen_it_was_opened_from():
    ctx = Ctx(owner_id=1, locale="ru", first_name="A", username="bot")
    assert _datas(screens_settings.docs(ctx, "m:set")[1])[-1] == "m:set"
    assert _datas(screens_settings.docs(ctx)[1])[-1] == "m:main"


def test_admin_summary_is_rich_with_html_fallback():
    blocks = rich.summary(
        "ru",
        "root",
        {
            "users": 2,
            "new_24h": 1,
            "dau": 1,
            "wau": 1,
            "mau": 1,
            "banned": 0,
            "business": 1,
            "paid_pro": 0,
            "paid_max": 0,
            "archive_entries": 5,
            "archive_bytes": 0,
        },
        {"adm.rich.access": "открыт"},
    ).blocks
    assert [b.type for b in blocks].count("details") == 3  # +бизнес
    assert rich.Panel("<b>x</b>", None) == "<b>x</b>"
