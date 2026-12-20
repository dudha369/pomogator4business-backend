"""Страж схемы: база после `aerich upgrade` совпадает с базой из моделей Tortoise.

Прод живёт на миграциях, тесты — на `generate_schemas()`. `aerich migrate` сравнивает
модели лишь с MODELS_STATE прошлой миграции, а не с реальной БД, поэтому расхождение
«миграция не создала то, что есть в модели» (так пропали `known_chats.owner_id` и
уникальные ключи часов) он НЕ видит и пишет «No changes detected». Этот тест строит
обе схемы на Postgres и сравнивает таблицы, столбцы (тип, null), первичные, уникальные и
обычные индексы по составу столбцов и внешние ключи. Имена и значения DEFAULT не
сравниваются: значения по умолчанию подставляет ORM, имена индексов нигде не нужны.
Только Postgres (на SQLite миграции не применяются).
"""

import os

import pytest
from aerich import Command
from tortoise import Tortoise

from config import ROOT_DIR, TORTOISE_ORM

pytestmark = pytest.mark.skipif(
    os.environ["DB_URL"].startswith("sqlite"),
    reason="миграции выполняются только на Postgres",
)

_COLUMNS = """
    SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull
    FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0
      AND NOT a.attisdropped"""
_INDEXES = """
    SELECT t.relname, i.indisprimary, i.indisunique,
           array_agg(a.attname ORDER BY k.ord)
    FROM pg_index i JOIN pg_class t ON t.oid = i.indrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) ON true
    JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
    WHERE n.nspname = 'public'
    GROUP BY t.relname, i.indexrelid, i.indisprimary, i.indisunique"""
_FOREIGN_KEYS = """
    SELECT conrelid::regclass::text, pg_get_constraintdef(oid)
    FROM pg_constraint WHERE contype = 'f' AND connamespace = 'public'::regnamespace"""


async def _snapshot() -> dict[str, set]:
    conn = Tortoise.get_connection("default")

    async def rows(sql):
        return [tuple(r.values()) for r in await conn.execute_query_dict(sql)]

    return {
        "столбцы": {tuple(r) for r in await rows(_COLUMNS)},
        "индексы": {(r[0], r[1], r[2], tuple(r[3])) for r in await rows(_INDEXES)},
        "внешние ключи": set(await rows(_FOREIGN_KEYS)),
    }


async def _reset() -> None:
    await Tortoise.get_connection("default").execute_script(
        "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
    )


async def test_migrations_build_the_same_schema_as_models():
    await Tortoise.init(config=TORTOISE_ORM)
    await _reset()
    await Tortoise.generate_schemas()
    from_models = await _snapshot()
    await _reset()
    await Tortoise.close_connections()

    command = Command(
        tortoise_config=TORTOISE_ORM,
        app="models",
        location=str(ROOT_DIR / "db" / "migrations"),
    )
    await command.init()
    await command.upgrade()
    from_migrations = await _snapshot()
    await Tortoise.close_connections()

    problems = []
    for part, expected in from_models.items():
        actual = from_migrations[part]
        problems += [
            f"{part}: в моделях есть, в миграциях нет: {x}"
            for x in sorted(expected - actual, key=str)
        ]
        problems += [
            f"{part}: в миграциях есть, в моделях нет: {x}"
            for x in sorted(actual - expected, key=str)
        ]
    assert not problems, "\n".join(problems)
