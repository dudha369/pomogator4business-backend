import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)

from app.features.archive.queries import get_recent_archive
from app.platform.i18n import LANGUAGE_NAMES, t
from app.platform.telegram.buttons import button
from db.models.connection import get_connection_by_owner
from db.models.user_locale import get_locale, set_locale

router = Router(name="settings")


def _language_keyboard():
    buttons = [
        [
            button(
                name,
                "language",
                callback_data=f"language:{code}",
            )
        ]
        for code, name in LANGUAGE_NAMES.items()
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@router.message(Command("language"))
async def cmd_language(message: Message):
    locale = await get_locale(message.from_user.id)
    await message.answer(t("language.title", locale), reply_markup=_language_keyboard())


@router.callback_query(F.data.startswith("language:"))
async def cb_language(call: CallbackQuery):
    new_locale = call.data.split(":")[1]
    await set_locale(call.from_user.id, new_locale)
    await call.message.edit_text(t("language.updated", new_locale))
    await call.answer()


@router.message(Command("archive"))
async def cmd_archive_view(message: Message):
    locale = await get_locale(message.from_user.id)
    connection = await get_connection_by_owner(message.from_user.id)
    if not connection:
        await message.answer(t("common.not_connected", locale))
        return

    entries = await get_recent_archive(connection["connection_id"], 20)
    if not entries:
        await message.answer(t("settings.archive_empty", locale))
        return

    lines = []
    for entry in entries:
        icon = "🗑" if entry["event"] == "deleted" else "✏️"
        lines.append(
            f"{icon} chat {entry['chat_id']}: {html.escape(repr(entry['old_text']), quote=False)}"
        )

    await message.answer(
        t("settings.archive_header", locale) + "\n".join(lines), parse_mode="html"
    )
