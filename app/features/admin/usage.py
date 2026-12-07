"""Популярность команд: счётчик в памяти, раз в минуту пачкой в `command_usage_daily`.

Только имя команды и число (содержимое не читается). `record` синхронный и дешёвый, чтобы
не добавлять запрос в БД на каждую команду; сбой записи возвращает буфер."""

import asyncio
import logging
from collections import Counter
from datetime import UTC, datetime

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F

from app.features.admin.models import CommandUsageDaily

logger = logging.getLogger("admin.usage")

FLUSH_SECONDS = 60
_MAX_BUFFER = 5000
_buffer: Counter = Counter()  # (команда, "n"|"e") → число


def record(command: str, error: bool = False) -> None:
    if len(_buffer) < _MAX_BUFFER:
        _buffer[(command[:48], "e" if error else "n")] += 1


async def _add(command: str, day, count: int, errors: int) -> None:
    rows = CommandUsageDaily.filter(command=command, day=day)
    if await rows.update(count=F("count") + count, errors=F("errors") + errors):
        return
    try:
        await CommandUsageDaily.create(
            command=command, day=day, count=count, errors=errors
        )
    except IntegrityError:  # параллельная запись создала строку раньше
        await rows.update(count=F("count") + count, errors=F("errors") + errors)


async def flush() -> int:
    global _buffer
    if not _buffer:
        return 0
    batch, _buffer = _buffer, Counter()
    day = datetime.now(UTC).date()
    names = {name for name, _ in batch}
    try:
        for name in names:
            errors = batch.get((name, "e"), 0)
            await _add(name, day, batch.get((name, "n"), 0) + errors, errors)
    except Exception:
        logger.exception("Статистика команд не записана")
        for key, value in batch.items():
            if len(_buffer) < _MAX_BUFFER:
                _buffer[key] += value
        return 0
    return len(names)


async def run_writer() -> None:
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        await flush()
