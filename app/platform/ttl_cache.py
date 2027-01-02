"""Кэш настроек, которые читаются на каждое сообщение и в фоновых циклах.

`cached("таблица", …)` — долгий кэш: сбрасывается записью в любую из этих таблиц
(`db_writes`), TTL — страховка на запись из другого процесса. `ttl_cache` — короткий
(5 с), для чтений, где такой подписки нет. `clear_all()` сбрасывает всё.
Сроки (`until`, `expires_at`) вызывающий проверяет сам ПОСЛЕ кэша."""

import copy
import functools
import time

from app.platform import db_writes

SHORT_TTL = 5
LONG_TTL = 300
_MAX_ENTRIES = 2000  # ключи по чатам копятся, а память на Render мала


class _Store(dict):
    generation = 0  # растёт при сбросе: чтение, начатое до него, не кэшируется

    def drop(self) -> None:
        self.clear()
        self.generation += 1


_stores: list[_Store] = []
_by_table: dict[str, list[_Store]] = {}
_on_clear: list = []
_on_write: dict[str, list] = {}


def _decorate(func, ttl: float, tables: tuple[str, ...]):
    store = _Store()
    _stores.append(store)
    for table in tables:
        _by_table.setdefault(table, []).append(store)

    @functools.wraps(func)
    async def wrapper(*args):
        now = time.monotonic()
        hit = store.get(args)
        if hit is not None and hit[0] > now:
            return copy.copy(hit[1])  # копия: вызывающий может менять dict/set
        generation = store.generation
        value = await func(*args)
        if generation == store.generation:
            if len(store) >= _MAX_ENTRIES:
                store.clear()
            store[args] = (now + ttl, value)
        return copy.copy(value)

    return wrapper


def ttl_cache(func):
    return _decorate(func, SHORT_TTL, ())


def cached(*tables: str, ttl: float = LONG_TTL):
    return lambda func: _decorate(func, ttl, tables)


def on_clear(callback) -> None:
    """Подписка на общий сброс (снимок часов, спящие циклы)."""
    _on_clear.append(callback)


def on_write(tables, callback) -> None:
    """Подписка на запись в любую из таблиц."""
    for table in tables:
        _on_write.setdefault(table, []).append(callback)


def _written(table: str) -> None:
    for store in _by_table.get(table, ()):
        store.drop()
    for callback in _on_write.get(table, ()):
        callback()


db_writes.subscribe(_written)


def clear_all() -> None:
    for store in _stores:
        store.drop()
    for callback in _on_clear:
        callback()
