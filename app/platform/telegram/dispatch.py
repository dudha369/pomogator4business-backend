"""Диспетчер команд: префикс → registry → CommandContext. Конечная точка цепочки
бизнес-сообщений (все middleware до него могли сообщение остановить)."""

import logging

from app.features.admin import usage
from app.features.alerts.bot import report
from app.features.limits.bot import can_use, gate
from app.features.security import signals
from app.platform.telegram import aliases
from app.platform.telegram.context import CommandContext
from app.platform.telegram.incoming import Incoming
from app.platform.telegram.registry import fold, registry
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.dispatch")


async def dispatch_command(message, inc: Incoming):
    if not inc.text:
        return
    prefix = inc.connection["prefix"]
    if not inc.text.startswith(prefix):
        return

    body = inc.text[len(prefix) :].strip()
    if not body:
        return

    parts = body.split(maxsplit=1)
    alias = parts[0].lower()
    args = parts[1] if len(parts) > 1 else ""

    cmd = await aliases.resolve(inc.connection["owner_id"], alias)
    # алиас без аргументов во время партии может быть догадкой (`.слово` в wordle):
    # сначала спрашиваем игру, основные имена команд она не перехватывает
    guess = not cmd or (not args and fold(alias) != cmd.name)
    if guess and await _run_fallbacks(inc, alias):
        return
    if not cmd:
        return

    if cmd.module in inc.disabled or (cmd.owner_only and not inc.is_owner):
        return
    if not await gate(inc.connection["owner_id"], cmd.module):
        return  # тариф: модуль закрыт или квота исчерпана (владельцу ушёл alert)
    signals.watch_commands(
        inc.connection["owner_id"]
    )  # всплеск — сигнал, не блокировка

    ctx = CommandContext(
        bot=inc.bot,
        message=inc.message,
        connection=inc.connection,
        args=args,
        locale=await get_locale(inc.connection["owner_id"]),
    )
    usage.record(cmd.name)
    try:
        await cmd.handler(ctx)
    except Exception:
        usage.record(cmd.name, error=True)
        # команду часто удаляют ДО выполнения: без этого при сбое она исчезает молча
        logger.exception("Сбой команды %s", cmd.name)
        await report(
            inc.connection["owner_id"], f"command_failed:{cmd.name}", name=cmd.name
        )


async def _run_fallbacks(inc: Incoming, alias: str) -> bool:
    handled = False
    for module, handler in registry.fallbacks():
        if inc.enabled(module) and await can_use(inc.connection["owner_id"], module):
            locale = await get_locale(inc.connection["owner_id"])
            if await handler(inc.bot, inc.connection, inc.message, locale, alias):
                handled = True
    return handled
