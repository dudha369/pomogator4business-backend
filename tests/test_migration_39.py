"""Миграция 39 (known_chats): чистая база (connection_id) и база как на Neon (owner_id)."""

import importlib.util
import os

import pytest
from tortoise import Tortoise

from config import ROOT_DIR

pytestmark = pytest.mark.skipif(
    os.environ["DB_URL"].startswith("sqlite"), reason="миграции только на Postgres"
)

_PATH = next((ROOT_DIR / "db" / "migrations" / "models").glob("39_*.py"))


async def _run_migration(conn) -> None:
    spec = importlib.util.spec_from_file_location("migration_39", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    await conn.execute_script(await module.upgrade(conn))


async def _rows(conn):
    rows = await conn.execute_query_dict(
        "SELECT owner_id, chat_id FROM known_chats ORDER BY owner_id, chat_id"
    )
    return [(r["owner_id"], r["chat_id"]) for r in rows]


async def test_clean_database_moves_owner_from_connections(database):
    """0_init создал known_chats с connection_id: владелец берётся из connections."""
    conn = Tortoise.get_connection("default")
    await conn.execute_script(
        """
        DROP TABLE known_chats;
        CREATE TABLE known_chats (
            id SERIAL NOT NULL PRIMARY KEY,
            connection_id VARCHAR(255) NOT NULL,
            chat_id BIGINT NOT NULL,
            CONSTRAINT uid_known_chats_connect_361370 UNIQUE (connection_id, chat_id)
        );
        INSERT INTO connections (connection_id, owner_id, owner_chat_id, is_enabled, prefix, created_at)
            VALUES ('c1', 7, 7, true, '.', now()), ('c2', 7, 7, true, '.', now());
        INSERT INTO known_chats (connection_id, chat_id)
            VALUES ('c1', 100), ('c2', 100), ('c1', 101), ('gone', 102);
        """
    )
    await _run_migration(conn)
    await _run_migration(conn)  # идемпотентность
    # c1/c2 одного владельца схлопнулись, строка без подключения удалена
    assert await _rows(conn) == [(7, 100), (7, 101)]
    await conn.execute_script(
        "INSERT INTO known_chats (owner_id, chat_id) VALUES (8, 1)"
    )
    with pytest.raises(Exception, match=r"unique|duplicate"):
        await conn.execute_script(
            "INSERT INTO known_chats (owner_id, chat_id) VALUES (8, 1)"
        )


async def test_neon_like_database_only_adds_missing_pieces(database):
    """На Neon owner_id уже есть, но без уникальности и с возможными дублями."""
    conn = Tortoise.get_connection("default")
    await conn.execute_script(
        """
        DROP TABLE known_chats;
        CREATE TABLE known_chats (
            id SERIAL NOT NULL PRIMARY KEY,
            owner_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL
        );
        INSERT INTO known_chats (owner_id, chat_id) VALUES (7, 100), (7, 100), (7, 101);
        """
    )
    await _run_migration(conn)
    await _run_migration(conn)
    assert await _rows(conn) == [(7, 100), (7, 101)]


async def test_already_correct_schema_is_untouched(database):
    """База из моделей (или повторный запуск): ничего не ломается и данные целы."""
    conn = Tortoise.get_connection("default")
    await conn.execute_script(
        "INSERT INTO known_chats (owner_id, chat_id) VALUES (7, 1)"
    )
    await _run_migration(conn)
    assert await _rows(conn) == [(7, 1)]
