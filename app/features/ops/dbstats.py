"""Счётчик запросов к БД по источникам (для /health/deep): кто не даёт базе спать.

Считаются вызовы клиента Tortoise (execute_query, execute_query_dict, execute_insert,
execute_many, execute_script), без текста запросов и значений. Источник: `update` (апдейт
Telegram, в том числе созданные из него фоновые задачи), `api` (запрос мини-приложения),
`loop:<имя>` (фоновая задача из spawn), иначе `other`. Хранится по минутам за последний
час, в памяти процесса. Хук ставится на классы клиентов один раз (`install`)."""

import asyncio
import functools
import time
from collections import Counter

from app.platform import log_context

WINDOW_MINUTES = 60
_METHODS = (
    "execute_query",
    "execute_query_dict",
    "execute_insert",
    "execute_many",
    "execute_script",
)

_buckets: dict[int, Counter] = {}
_originals: list[tuple[type, str, object]] = []


def source() -> str:
    ctx = log_context.current()
    if "upd" in ctx:
        return "update"
    if "req" in ctx:
        return "api"
    try:
        name = asyncio.current_task().get_name()
    except (AttributeError, RuntimeError):
        return "other"
    # безымянные задачи asyncio называются Task-N: это не цикл проекта
    return "other" if name.startswith("Task-") else f"loop:{name}"


def record(now: float | None = None) -> None:
    minute = int((now or time.time()) // 60)
    bucket = _buckets.get(minute)
    if bucket is None:
        bucket = _buckets[minute] = Counter()
        for old in [m for m in _buckets if m <= minute - WINDOW_MINUTES]:
            del _buckets[old]
    bucket[source()] += 1


def summary(now: float | None = None) -> dict:
    """{"hour": {источник: запросов}, "total": N} за последние WINDOW_MINUTES минут."""
    minute = int((now or time.time()) // 60)
    hour: Counter = Counter()
    for m, bucket in _buckets.items():
        if m > minute - WINDOW_MINUTES:
            hour.update(bucket)
    return {"hour": dict(hour.most_common()), "total": sum(hour.values())}


def reset() -> None:
    _buckets.clear()


def _wrap(method):
    @functools.wraps(method)
    async def counted(self, *args, **kwargs):
        record()
        return await method(self, *args, **kwargs)

    return counted


def _client_classes() -> list[type]:
    from tortoise.backends.asyncpg import client as pg
    from tortoise.backends.sqlite import client as lite

    return [
        pg.AsyncpgDBClient,
        pg.TransactionWrapper,
        lite.SqliteClient,
        lite.SqliteTransactionWrapper,
    ]


def install() -> None:
    """Идемпотентно. Подклассы без собственного метода берут обёртку родителя."""
    if _originals:
        return
    for cls in _client_classes():
        for name in _METHODS:
            method = cls.__dict__.get(name)
            if method is not None:
                _originals.append((cls, name, method))
                setattr(cls, name, _wrap(method))


def uninstall() -> None:
    while _originals:
        cls, name, method = _originals.pop()
        setattr(cls, name, method)
