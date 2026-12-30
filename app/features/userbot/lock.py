"""Блокировка «клиенты юзербота запущены только в одном процессе».

Render при деплое на время держит два процесса; одна сессия Telegram в двух процессах
может быть аннулирована (AUTH_KEY_DUPLICATED). Поэтому клиенты стартуют только под
advisory lock Postgres на ВЫДЕЛЕННОМ соединении: оно живёт, пока держится блокировка, а
сервер снимает её сам, если процесс умер.

Нужно прямое подключение к Postgres: через pgbouncer в режиме transaction pooling
(`-pooler` в имени хоста Neon) блокировка уровня сессии ненадёжна.
"""

import asyncio
import hashlib
import logging
import time
from urllib.parse import parse_qs, unquote, urlsplit

from config import settings

logger = logging.getLogger("bot.userbot.lock")

# стабильный bigint-ключ: одна блокировка на всё приложение
LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"pomogator4business:userbot").digest()[:8], "big", signed=True
)
_CONNECT_TIMEOUT = 10
_LOG_EVERY = 300  # секунд: повторы «занята»/«нет соединения» не чаще
# сервер сам замечает мёртвого клиента (убитый процесс не закрыл TCP) и снимает
# блокировку примерно за 90 секунд, а не за часы по умолчанию Linux
_KEEPALIVE = {
    "tcp_keepalives_idle": "60",
    "tcp_keepalives_interval": "10",
    "tcp_keepalives_count": "3",
    "application_name": "pomogator-userbot-lock",
}
# чужая блокировка: сколько живёт и простаивает держащее её соединение
_HOLDER_SQL = """
SELECT extract(epoch FROM now() - a.backend_start)::int AS age,
       extract(epoch FROM now() - a.state_change)::int AS idle
FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1
  AND ((l.classid::bigint << 32) | l.objid::bigint) = $1
"""
_logged: dict[str, float] = {}


def _due(key: str) -> bool:
    now = time.monotonic()
    if key in _logged and now - _logged[key] < _LOG_EVERY:
        return False
    _logged[key] = now
    return True


async def _log_busy(conn) -> None:
    if not _due("busy"):
        return
    try:
        row = await conn.fetchrow(_HOLDER_SQL, LOCK_KEY)
    except Exception:
        row = None
    age, idle = (row["age"], row["idle"]) if row else ("?", "?")
    logger.warning(
        "Блокировка юзербота занята другим соединением (живёт %sс, простаивает %sс)",
        age,
        idle,
    )


def _pg_kwargs(dsn: str) -> dict:
    """`asyncpg://u:p@host/db?ssl=true` (формат Tortoise) -> аргументы asyncpg.connect."""
    parts = urlsplit(dsn)
    query = parse_qs(parts.query)
    ssl = (query.get("ssl") or query.get("sslmode") or [""])[0].lower()
    return {
        "host": parts.hostname,
        "port": parts.port or 5432,
        "user": unquote(parts.username or "") or None,
        "password": unquote(parts.password or "") or None,
        "database": parts.path.lstrip("/") or None,
        "ssl": True if ssl in ("true", "1", "require", "verify-full") else None,
        "timeout": _CONNECT_TIMEOUT,
        "command_timeout": _CONNECT_TIMEOUT,
        "server_settings": dict(_KEEPALIVE),
    }


def is_postgres(dsn: str) -> bool:
    return dsn.startswith(("asyncpg://", "postgres://", "postgresql://"))


async def _close(conn) -> None:
    """Обрыв сети не должен ронять цикл менеджера: не закрылось штатно — рвём."""
    try:
        await conn.close(timeout=2)
    except Exception:
        conn.terminate()


class PgAdvisoryLock:
    def __init__(self, dsn: str | None = None):
        self._dsn = dsn or settings.DB_URL
        self._conn = None
        self.lost = asyncio.Event()  # соединение потеряно — блокировки больше нет

    async def acquire(self) -> bool:
        import asyncpg

        self.lost.clear()
        try:
            conn = await asyncpg.connect(**_pg_kwargs(self._dsn))
        except Exception as exc:
            if _due("connect"):
                logger.warning(
                    "Блокировка юзербота: нет соединения (%s)", type(exc).__name__
                )
            return False
        try:
            got = await conn.fetchval("SELECT pg_try_advisory_lock($1)", LOCK_KEY)
        except Exception:
            await _close(conn)
            return False
        if not got:
            await _log_busy(conn)
            await _close(conn)
            return False
        conn.add_termination_listener(lambda _c: self.lost.set())
        self._conn = conn
        return True

    async def check(self) -> bool:
        """Heartbeat: соединение живо (и не даёт ему простаивать)."""
        if self._conn is None or self.lost.is_set():
            return False
        try:
            await self._conn.fetchval("SELECT 1")
        except Exception:
            self.lost.set()
            return False
        return True

    async def release(self) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            if not conn.is_closed():
                await conn.execute("SELECT pg_advisory_unlock($1)", LOCK_KEY)
        except Exception:
            logger.debug("pg_advisory_unlock не выполнен", exc_info=True)
        finally:
            await _close(conn)


class LocalLock:
    """Для SQLite (тесты, локальный запуск): исключение только внутри процесса."""

    _held = False

    def __init__(self):
        self.lost = asyncio.Event()
        self._mine = False

    async def acquire(self) -> bool:
        if LocalLock._held:
            return False
        LocalLock._held = self._mine = True
        self.lost.clear()
        return True

    async def check(self) -> bool:
        return self._mine and not self.lost.is_set()

    async def release(self) -> None:
        if self._mine:
            LocalLock._held = self._mine = False


def make_lock() -> PgAdvisoryLock | LocalLock:
    return PgAdvisoryLock() if is_postgres(settings.DB_URL) else LocalLock()
