"""Общее для игр: язык владельца, кнопки чужого (старого) сообщения, «Ещё раз»."""

from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.platform.emoji import E
from app.platform.i18n import t
from db.models.connection import get_connection
from db.models.user_locale import get_locale


async def owner_locale(connection_id) -> str:
    connection = await get_connection(connection_id)
    return await get_locale(connection["owner_id"]) if connection else "ru"


async def is_stale(call: CallbackQuery, game: dict, locale: str) -> bool:
    """Партия на чат одна: кнопки прежнего сообщения не должны ходить в новой.
    True — нажатие уже отвечено."""
    if game["message_id"] in (None, call.message.message_id):
        return False
    await call.answer(t("games.stale", locale))
    return True


def again_markup(game: str, locale: str) -> InlineKeyboardMarkup:
    button = InlineKeyboardButton(
        text=t("games.btn_again", locale),
        callback_data=f"again:{game}",
        style="primary",
        icon_custom_emoji_id=E.refresh.id,
    )
    return InlineKeyboardMarkup(inline_keyboard=[[button]])
