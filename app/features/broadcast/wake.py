"""Будильник воркера рассылок: в простое он спит, а не опрашивает БД каждые 3 секунды.

`nudge()` зовут после фиксации изменения (запуск, возобновление, отмена, повтор): воркер
просыпается сразу. Без события он проснётся к ближайшему `scheduled_at` или по страховочному
таймеру (на случай, когда изменение сделал другой процесс при деплое Render).
Event создаётся лениво внутри цикла воркера: так он не привязан к чужому event loop."""

import asyncio

_event: asyncio.Event | None = None


def event() -> asyncio.Event:
    global _event
    if _event is None:
        _event = asyncio.Event()
    return _event


def reset() -> None:
    """Для тестов и перезапуска цикла: следующий вызов создаст Event в нужном loop."""
    global _event
    _event = None


def nudge() -> None:
    if _event is not None:
        _event.set()
