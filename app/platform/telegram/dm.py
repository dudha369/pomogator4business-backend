"""Команды в личке с ботом: `/readall 6h nofav` и `.readall` (с префиксом из
настроек подключения). Работают только команды со scope "bot" или "both"
(см. app/platform/telegram/registry.py); остальные — только в бизнес-чатах.

Роутер подключается последним в bot_instance.setup_routes(), поэтому
служебные /start, /language, /settings и т.п. из app/features/menu/bot.py
обрабатываются раньше и сюда не попадают."""

import logging

from aiogram import Bot, F, Router
from aiogram.types import InlineKeyboardMarkup, Message

from app.features.limits.bot import gate
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from app.platform.telegram.context import CommandContext
from app.platform.telegram.registry import registry
from db.models.command_alias import get_command_alias
from db.models.connection import get_connection_by_owner
from db.models.module_settings import list_disabled_modules
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.dm_commands")
router = Router(name="bot_commands")


def split_command(text: str, prefix: str):
    """'/readall@mybot 6h' -> ('readall', '6h'); '.readall' -> ('readall', '').
    Возвращает None, если текст не похож на команду."""
    text = text.strip()
    is_slash = text.startswith("/")
    if is_slash:
        body = text[1:]
    elif prefix and text.startswith(prefix):
        body = text[len(prefix) :]
    else:
        return None

    body = body.strip()
    if not body:
        return None
    parts = body.split(maxsplit=1)
    alias = parts[0].lower()
    if is_slash:
        alias = alias.split("@", 1)[0]  # /cmd@botname
    return alias, (parts[1] if len(parts) > 1 else "")


async def _refuse(message: Message, locale: str, key: str, action=None) -> None:
    """Отказ с заголовком и, если есть куда идти, кнопкой (подпись, иконка, callback)."""
    markup = None
    if action:
        label, icon, data = action
        go = button(t(label, locale), icon, callback_data=data)
        markup = InlineKeyboardMarkup(inline_keyboard=[[go]])
    await message.answer(t(key, locale), parse_mode="html", reply_markup=markup)


@router.message(F.chat.type == "private", F.text)
async def on_dm_command(message: Message, bot: Bot):
    user = message.from_user
    if user is None:
        return

    connection = await get_connection_by_owner(user.id)
    prefix = connection["prefix"] if connection else "."
    parsed = split_command(message.text, prefix)
    if parsed is None:
        return
    alias, args = parsed

    cmd = registry.find(alias)
    if cmd is None and connection:
        target = await get_command_alias(user.id, alias)
        if target:
            cmd = registry.find(target)
    if cmd is None:
        return  # не наша команда — молчим, как и раньше

    locale = await get_locale(user.id)

    if cmd.scope not in ("bot", "both"):
        # подсказываем только для явных /команд, чтобы не отвечать на любой «.текст»
        if message.text.startswith("/"):
            await _refuse(message, locale, "common.chat_only_command")
        return

    if not connection or not connection["is_enabled"]:
        await _refuse(
            message,
            locale,
            "common.not_connected",
            ("common.btn.connect", "bot", "m:biz"),
        )
        return

    if cmd.module in await list_disabled_modules(connection["connection_id"]):
        await _refuse(
            message,
            locale,
            "common.module_disabled",
            ("menu.btn.functions", "functions", "m:fn"),
        )
        return
    if not await gate(user.id, cmd.module):
        return

    ctx = CommandContext(
        bot=bot,
        message=message,
        connection=connection,
        args=args,
        locale=locale,
        dm=True,
    )
    try:
        await cmd.handler(ctx)
    except Exception:
        logger.exception("Сбой команды %s в личке", cmd.name)
