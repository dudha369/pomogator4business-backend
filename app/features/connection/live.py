"""Живая сверка бизнес-подключения с Telegram (`getBusinessConnection`).

Telegram присылает апдейт `business_connection` только когда бот доступен: если сервис
был выключен дольше суток, отключение теряется, и в таблице подключение остаётся
«включённым». Поэтому состояние сверяется вручную: при нажатии «Проверить», при
открытии меню (кэш на минуту) и при старте приложения. В горячем пути обработки
сообщений вызовов нет."""

import asyncio
import json
import logging
import time

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramRetryAfter,
)

from app.features.admin import gate
from app.platform.ttl_cache import clear_all
from db.models.connection import Connection, upsert_connection

logger = logging.getLogger("bot.connection")

CACHE_SECONDS = 60
STARTUP_DELAY = 10  # дать приложению подняться, прежде чем ходить в Telegram
STARTUP_PACE = 0.1  # пауза между подключениями: далеко от лимита Bot API

# результаты сверки
ENABLED = "enabled"
DISABLED = "disabled"  # Telegram ответил: подключение выключено
GONE = "gone"  # Telegram не знает такого подключения
UNKNOWN = "unknown"  # ответа нет (сеть, лимиты): таблицу не трогаем

_GONE_MARKERS = ("business_connection_invalid", "business connection not found")
_checked: dict[str, float] = {}


def connection_fields(connection) -> dict:
    """Поля строки `connections` из объекта Telegram (общие для апдейта и сверки)."""
    rights = connection.rights.model_dump(mode="json") if connection.rights else {}
    return {
        "connection_id": connection.id,
        "owner_id": connection.user.id,
        "owner_chat_id": connection.user_chat_id,
        "is_enabled": connection.is_enabled,
        "owner_name": connection.user.full_name,
        "owner_username": connection.user.username,
        "rights_json": json.dumps(rights, ensure_ascii=False),
    }


def _same(row: dict, fields: dict) -> bool:
    def rights(raw):
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    return bool(row["is_enabled"]) == bool(fields["is_enabled"]) and rights(
        row.get("rights_json")
    ) == rights(fields["rights_json"])


async def verify(bot, row: dict) -> str:
    """Один живой вызов; таблица обновляется по ответу и по понятной ошибке."""
    connection_id = row["connection_id"]
    try:
        live = await bot.get_business_connection(business_connection_id=connection_id)
    except TelegramBadRequest as exc:
        text = str(exc).lower()
        if any(marker in text for marker in _GONE_MARKERS):
            await Connection.filter(connection_id=connection_id).update(
                is_enabled=False
            )
            clear_all()
            return GONE
        # текст ошибки Telegram (без содержимого) нужен, чтобы дополнить маркеры
        logger.exception("getBusinessConnection: неизвестный отказ Telegram")
        return UNKNOWN
    except (TelegramRetryAfter, TelegramAPIError):
        logger.warning("getBusinessConnection: Telegram не ответил", exc_info=True)
        return UNKNOWN
    except Exception:
        logger.exception("getBusinessConnection: сбой сверки подключения")
        return UNKNOWN

    fields = connection_fields(live)
    if not _same(row, fields):
        await upsert_connection(**fields)
    return ENABLED if live.is_enabled else DISABLED


async def verify_cached(bot, row: dict, *, force: bool = False) -> str | None:
    """То же с коротким кэшем: меню не должно ходить в Telegram на каждое открытие.
    None — сверка не нужна (недавно уже проверяли)."""
    now = time.monotonic()
    connection_id = row["connection_id"]
    last = _checked.get(connection_id)
    # `None`, а не 0: у только что запущенной машины `monotonic()` меньше окна кэша, и
    # непроверенное подключение выглядело бы «недавно проверенным»
    if not force and last is not None and last + CACHE_SECONDS > now:
        return None
    result = await verify(bot, row)
    if result != UNKNOWN:  # неудача не должна «замораживать» кэш
        _checked[connection_id] = now
    return result


async def reconcile_all(bot, *, delay: float = STARTUP_DELAY) -> dict[str, int]:
    """Сверка всех включённых подключений при старте. Не блокирует запуск (spawn)."""
    await asyncio.sleep(delay)
    counts = {ENABLED: 0, DISABLED: 0, GONE: 0, UNKNOWN: 0}
    rows = await Connection.filter(is_enabled=True).values()
    for row in rows:
        if await gate.paused(row["owner_id"]):  # забаненным Telegram не дёргаем
            continue
        counts[await verify_cached(bot, row, force=True) or UNKNOWN] += 1
        await asyncio.sleep(STARTUP_PACE)
    logger.info("connections.reconcile %s", counts)
    return counts
