"""Сводка по приложению для итога запуска и /status: только счётчики и режимы.

Содержимого переписок здесь нет и быть не может (как и во всей админ-части)."""

import logging
import platform

import aiogram

from app.features.admin import flags, gate
from app.features.menu.models import BotUser
from app.features.mirror.models import MirrorBot
from app.features.userbot.models import UserbotSession
from db.models.connection import Connection

logger = logging.getLogger("bot.ops")


async def _count(query) -> int | None:
    """Число или None: сводка не должна падать из-за одного запроса."""
    try:
        return await query.count()
    except Exception:
        logger.warning("Сводка: счётчик не получен", exc_info=True)
        return None


async def _modes() -> dict:
    try:
        maintenance = await flags.maintenance()
        access = await flags.access()
        limited = [
            name
            for name in flags.FEATURES
            if (await flags.feature(name))["mode"] != "on"
        ]
        return {
            "maintenance": maintenance.mode if maintenance else None,
            "access": access["mode"],
            "features_off": limited,
        }
    except Exception:
        logger.warning("Сводка: режимы не получены", exc_info=True)
        return {"maintenance": None, "access": None, "features_off": []}


async def collect() -> dict:
    try:
        bans = len(await gate.active_bans())
    except Exception:
        bans = None
    return {
        "python": platform.python_version(),
        "aiogram": aiogram.__version__,
        "users": await _count(BotUser.all()),
        "connections": await _count(Connection.filter(is_enabled=True)),
        "mirrors": await _count(MirrorBot.filter(is_active=True)),
        "userbots": await _count(UserbotSession.filter(status="active")),
        "bans": bans,
        **await _modes(),
    }
