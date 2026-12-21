"""Уведомления о подключении и отключении бизнес-бота (транспорт)."""

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, WebAppInfo

from app.features.connection import marks
from app.features.menu import service
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from app.platform.telegram.settings_links import EDIT_PROFILE, settings_button
from app.platform.utils import log_suppressed
from config import settings
from db.models.user_locale import get_locale


async def _state(owner_id: int, enabled: bool, rights_json: str | None):
    if not enabled:
        return "off", ()
    if await service.needs_consent(owner_id):
        return "pending", ()
    missing = service.missing_rights(rights_json)
    return ("rights", missing) if missing else ("ok", ())


def _render(kind: str, missing: tuple[str, ...], locale: str):
    rows = []
    fmt = {}
    if kind == "rights":
        fmt["missing"] = ", ".join(t(f"menu.right.{r}", locale) for r in missing)
        rows = [
            [
                settings_button(
                    locale, "connection.btn.rights", EDIT_PROFILE, "settings", "primary"
                )
            ]
        ]
    elif kind == "off":
        rows = [
            [
                settings_button(
                    locale, "connection.btn.reconnect", EDIT_PROFILE, "bot", "success"
                )
            ]
        ]
    elif kind == "ok":
        rows.append(
            [
                button(
                    t("connection.btn.features", locale),
                    "functions",
                    "primary",
                    callback_data="m:fn",
                )
            ]
        )
        row = []
        if settings.WEBAPP_URL:
            url = f"{settings.WEBAPP_URL.rstrip('/')}/archive"
            row.append(
                button(
                    t("connection.btn.archive", locale),
                    "archive",
                    web_app=WebAppInfo(url=url),
                )
            )
        row.append(
            button(t("connection.btn.menu", locale), "home", callback_data="m:main")
        )
        rows.append(row)
    text = t(f"connection.notice.{kind}", locale, **fmt)
    return text, InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def _delete_previous(bot: Bot, owner_id: int, chat_id: int) -> None:
    mark = marks.get(owner_id)
    if not mark or mark.bot_id != getattr(bot, "id", None):
        return
    marks.forget(owner_id, mark.message_id)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=mark.message_id)
    except Exception:  # старше 48 часов или уже удалено человеком
        log_suppressed("app/features/connection/notices.py:delete", benign=True)


async def post(
    bot: Bot, owner_id: int, chat_id: int, enabled: bool, rights_json: str | None
) -> None:
    """Присылает уведомление о состоянии и убирает предыдущее (или инструкцию)."""
    kind, missing = await _state(owner_id, enabled, rights_json)
    text, markup = _render(kind, missing, await get_locale(owner_id))
    sent = await bot.send_message(
        chat_id=chat_id, text=text, reply_markup=markup, parse_mode="html"
    )
    await _delete_previous(bot, owner_id, chat_id)
    if message_id := getattr(sent, "message_id", None):
        marks.remember(owner_id, getattr(bot, "id", None), kind, message_id)


async def rights_changed(
    bot: Bot, owner_id: int, chat_id: int, rights_json: str | None
) -> None:
    """Выдали недостающие разрешения: «Почти готово» сменяется на «Бот подключён»."""
    mark = marks.get(owner_id)
    if mark and mark.kind == "rights" and not service.missing_rights(rights_json):
        await post(bot, owner_id, chat_id, True, rights_json)
