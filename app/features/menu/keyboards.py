"""Кнопки меню. Состояние статус-кнопки передаётся и словами (на случай клиента без
`style`), и цветом: зелёная — всё хорошо, синяя — не подключено, красная — проблема."""

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)

from app.features.menu.service import State
from app.platform.i18n import t
from config import settings

_STYLE = {State.ok: "success", State.off: "primary", State.problem: "danger"}


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    cleaned = [[b for b in row if b] for row in rows]  # None — недоступная кнопка
    return InlineKeyboardMarkup(inline_keyboard=[row for row in cleaned if row])


def btn(locale: str, key: str, data: str, **fmt) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t(key, locale, **fmt), callback_data=data)


def back(locale: str, to: str = "m:main") -> list[InlineKeyboardButton]:
    return [btn(locale, "menu.btn.back", to)]


def status_button(
    locale: str, kind: str, state: State, data: str
) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=t(f"menu.btn.{kind}.{state}", locale),
        callback_data=data,
        style=_STYLE[state],
    )


def webapp_button(locale: str, key: str, path: str = "") -> InlineKeyboardButton | None:
    if not settings.WEBAPP_URL:
        return None
    return InlineKeyboardButton(
        text=t(key, locale),
        web_app=WebAppInfo(url=f"{settings.WEBAPP_URL.rstrip('/')}{path}"),
    )


def link_button(locale: str, key: str, url: str) -> InlineKeyboardButton | None:
    return InlineKeyboardButton(text=t(key, locale), url=url) if url else None


def copy_button(locale: str, username: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=t("menu.btn.copy", locale, username=username),
        copy_text=CopyTextButton(text=f"@{username}"),
    )
