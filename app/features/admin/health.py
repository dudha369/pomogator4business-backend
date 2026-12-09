"""Здоровье системы для админ-панели (задача 30). Основа — `ops.health.collect` (то же, что
`/health/deep`): БД, миграции, vault, вебхук, блокировка юзербота, бэкфилл, ошибки. Здесь
только добавки: размер БД, бюджет VirusTotal, версия сборки, какие env заданы (да/нет).
"""

from tortoise import Tortoise

from app.features.linkscan.providers import PROVIDERS
from app.features.ops import health as ops_health

_TABLES_SQL = """
SELECT relname AS name, pg_total_relation_size(c.oid) AS bytes
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname = 'public'
ORDER BY bytes DESC LIMIT 8
"""


async def db_size() -> dict:
    """Размер БД и крупнейшие таблицы (для квот Neon). Не Postgres — пусто."""
    conn = Tortoise.get_connection("default")
    try:
        total = await conn.execute_query_dict(
            "SELECT pg_database_size(current_database()) AS bytes"
        )
        tables = await conn.execute_query_dict(_TABLES_SQL)
    except Exception:  # SQLite в тестах и сбой запроса: панель не должна падать
        return {"bytes": None, "tables": []}
    return {"bytes": int(total[0]["bytes"]), "tables": tables}


def virustotal() -> dict:
    for provider in PROVIDERS:
        if provider.name == "virustotal":
            return {
                "enabled": provider.enabled(),
                "used": provider.daily.used,
                "limit": provider.daily.limit,
                "exhausted": provider.daily.blocked,
            }
    return {"enabled": False, "used": 0, "limit": 0, "exhausted": False}


async def collect() -> dict:
    """Отчёт `ops.health` (checks, env, build, retention…) плюс размер БД и бюджет VT."""
    report = await ops_health.collect(deep=True)
    return {
        **report.model_dump(mode="json"),
        "db": await db_size(),
        "virustotal": virustotal(),
    }
