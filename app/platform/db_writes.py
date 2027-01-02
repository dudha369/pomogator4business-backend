"""Сообщает подписчикам, в какую таблицу прошла запись (любым путём через Tortoise).

Нужно долгим кэшам (`ttl_cache`): сброс по самой SQL-записи не зависит от того, вспомнил
ли автор нового кода позвать `clear_all()`. В транзакции сообщение повторяется после
commit: между запросом и commit другой читатель мог закэшировать старое значение.
Запись из другого процесса и руками в `psql` здесь не видна — для неё есть TTL."""

import functools
import re
from collections.abc import Callable

from tortoise.backends.asyncpg import client as pg
from tortoise.backends.sqlite import client as lite

_WRITE_RE = re.compile(
    r'^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+"?(\w+)"?', re.IGNORECASE
)
_METHODS = ("execute_query", "execute_query_dict", "execute_insert", "execute_many")
_TRANSACTIONS = (pg.TransactionWrapper, lite.SqliteTransactionWrapper)
_listeners: list[Callable[[str], None]] = []
_uncommitted: set[str] = set()


def subscribe(callback: Callable[[str], None]) -> None:
    _listeners.append(callback)


def table_of(query: str) -> str | None:
    match = _WRITE_RE.match(query)
    return match[1] if match else None


def _notify(table: str) -> None:
    for callback in _listeners:
        callback(table)


def _wrap_execute(method):
    @functools.wraps(method)
    async def wrapped(self, query, *args, **kwargs):
        table = table_of(query)
        try:
            return await method(self, query, *args, **kwargs)
        finally:
            if table:
                if isinstance(self, _TRANSACTIONS):
                    _uncommitted.add(table)
                _notify(table)

    return wrapped


def _wrap_commit(method):
    @functools.wraps(method)
    async def wrapped(self):
        await method(self)
        while _uncommitted:  # лишний сброс чужой таблицы безвреден
            _notify(_uncommitted.pop())

    return wrapped


def _install() -> None:
    for cls in (pg.AsyncpgDBClient, lite.SqliteClient, *_TRANSACTIONS):
        for name in _METHODS:
            if name in cls.__dict__:
                setattr(cls, name, _wrap_execute(cls.__dict__[name]))
    for cls in _TRANSACTIONS:
        cls.commit = _wrap_commit(cls.__dict__["commit"])


_install()  # один раз при импорте модуля
