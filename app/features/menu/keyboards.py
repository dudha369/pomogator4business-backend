"""Кнопки меню. Состояние статус-кнопки передаётся и словами (на случай клиента без
`style`), и цветом: зелёная — всё хорошо, синяя — не подключено, красная — проблема."""

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)

from app.features.menu.service import State
from app.platform.i18n import LANGUAGE_NAMES, t
from app.platform.telegram.buttons import button
from config import settings

_STYLE = {State.ok: "success", State.off: "primary", State.problem: "danger"}
_KIND_ICON = {"biz": "bot", "mirror": "mirror", "userbot": "userbot"}


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    cleaned = [[b for b in row if b] for row in rows]  # None — недоступная кнопка
    return InlineKeyboardMarkup(inline_keyboard=[row for row in cleaned if row])


def btn(
    locale: str, key: str, data: str, icon: str, style: str | None = None, **fmt
) -> InlineKeyboardButton:
    return button(t(key, locale, **fmt), icon, style, callback_data=data)


def back(locale: str, to: str = "m:main") -> list[InlineKeyboardButton]:
    return [btn(locale, "menu.btn.back", to, "back")]


def status_button(
    locale: str, kind: str, state: State, data: str
) -> InlineKeyboardButton:
    return button(
        t(f"menu.btn.{kind}.{state}", locale),
        _KIND_ICON[kind],
        _STYLE[state],
        callback_data=data,
    )


def webapp_button(
    locale: str, key: str, icon: str, path: str = ""
) -> InlineKeyboardButton | None:
    if not settings.WEBAPP_URL:
        return None
    url = f"{settings.WEBAPP_URL.rstrip('/')}{path}"
    return button(t(key, locale), icon, web_app=WebAppInfo(url=url))


def link_button(
    locale: str, key: str, url: str, icon: str
) -> InlineKeyboardButton | None:
    return button(t(key, locale), icon, url=url) if url else None


def copy_button(locale: str, username: str) -> InlineKeyboardButton:
    return button(
        t("menu.btn.copy", locale, username=username),
        "copy",
        "primary",
        copy_text=CopyTextButton(text=f"@{username}"),
    )


# пока флагов нет в реестре, они остаются обычными символами в начале подписи
_FLAGS = {"ru": "🇷🇺", "en": "🇬🇧", "uk": "🇺🇦"}


def language_rows(current: str | None, prefix: str) -> list[list]:
    """Кнопки выбора языка; выбранный подсвечен."""
    return [
        [
            button(
                f"{_FLAGS[code]} {name}",
                None,
                "success" if code == current else None,
                callback_data=f"{prefix}:{code}",
            )
        ]
        for code, name in LANGUAGE_NAMES.items()
    ]
