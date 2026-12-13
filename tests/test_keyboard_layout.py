"""Подписи кнопок помещаются на телефоне, значок «Назад» — анимированный TGS."""

import gzip
import json

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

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
