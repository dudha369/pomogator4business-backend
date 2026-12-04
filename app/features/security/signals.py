"""Сигналы подозрительной активности. Без aiogram.

`record()` — синхронный и дешёвый (счётчик в памяти): его можно звать из горячих путей.
Раз в `SECURITY_FLUSH_SECONDS` буфер пишется в `security_events` пачкой (одна строка на
человека и вид), затем для затронутых людей пересчитывается оценка (`service.evaluate`).
Содержимого сообщений здесь нет: только id, вид и счётчик."""

import asyncio
import logging
from collections import Counter

from app.features.security import limiter, scoring
from config import settings

logger = logging.getLogger("bot.security")

_buffer: Counter[tuple[int, str]] = Counter()
_MAX_BUFFER = 10_000


def record(user_id: int, kind: str, count: int = 1) -> None:
    """Не бросает. Неизвестный вид — ошибка разработчика: в журнал, но поток не рвём."""
    if kind not in scoring.WEIGHTS:
        logger.error("Неизвестный вид сигнала безопасности: %s", kind)
        return
    key = (user_id, kind)
    if key in _buffer or len(_buffer) < _MAX_BUFFER:
        _buffer[key] += count


def watch_commands(owner_id: int) -> None:
    """Команда владельца в бизнес-чате: сверх нормы в минуту — только сигнал, не блокировка."""
    if limiter.hit("cmd", owner_id, settings.SECURITY_CMD_BURST_PER_MINUTE) is not None:
        record(owner_id, "cmd_burst")


def pending() -> int:
    return len(_buffer)


async def flush() -> int:
    """Пишет буфер и оценивает затронутых людей. Возвращает число записанных строк.
    Сбой БД: буфер возвращается (ограниченно) и сбой уходит в журнал ошибок."""
    global _buffer
    if not _buffer:
        return 0
    batch, _buffer = _buffer, Counter()
    from app.features.admin.roles import is_staff
    from app.features.security import service
    from app.features.security.models import SecurityEvent

    try:
        users = {user_id for user_id, _ in batch}
        skip = {u for u in users if await is_staff(u)}
        rows = [
            SecurityEvent(
                user_id=user_id,
                kind=kind,
                weight=scoring.row_weight(kind, count),
                details={"count": count},
            )
            for (user_id, kind), count in batch.items()
            if user_id not in skip
        ]
        if rows:
            await SecurityEvent.bulk_create(rows)
        for user_id in sorted(users - skip):
            await service.evaluate(user_id)
    except Exception:
        logger.exception("Сигналы безопасности не записаны")
        for key, count in batch.items():  # вернуть: не терять сигналы из-за сбоя БД
            if len(_buffer) < _MAX_BUFFER:
                _buffer[key] += count
        return 0
    return len(batch)


async def run_writer() -> None:
    """Фоновый цикл (запускается в lifespan через `spawn`)."""
    ticks = 0
    while True:
        await asyncio.sleep(settings.SECURITY_FLUSH_SECONDS)
        await flush()
        ticks += 1
        if ticks % 12 == 0:
            limiter.purge()
