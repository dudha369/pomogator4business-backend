"""Метрики, планы и их лимиты. Источники по приоритету: таблица `plan_limits` (админ-панель,
задача 30, снимок в памяти) > env > код.

Лимит `None` — без ограничений, `0` — запрещено. В env: `PLAN_LIMITS_FREE="mirrors=1,
linkscan_checks_day=50"`; `-1` значит «без лимита», не названные метрики берут значение
из `DEFAULTS`.
Доступ тарифов к модулям команд — в БД (`PlanFeature`, см. `limits.modules`)."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from config import settings

logger = logging.getLogger("limits")

PLAN_NAMES = ("free", "pro", "max")
ADMIN = "admin"  # виртуальный план владельца проекта (ADMIN_USER_IDS): без лимитов


@dataclass(frozen=True)
class Metric:
    # state — текущее состояние (чаты, зеркала): считает вызывающий;
    # window — счётчик событий за сутки; value — значение плана, не счётчик
    kind: Literal["state", "window", "value"]
    effect: str = "default"  # ключ текста `limits.effect.<effect>` для предупреждения


METRICS: dict[str, Metric] = {
    # подключены (задача 22)
    "mirrors": Metric("state", "mirrors"),
    "linkscan_checks_day": Metric("window", "linkscan_checks_day"),
    # группы и каналы в архиве (17.2): проверяется при включении чата
    "archive_groups": Metric("state"),
    # люди под наблюдением профиля (18)
    "watched_people": Metric("state"),
    # как часто проверять профиль (52): значение плана в минутах
    "watch_interval_minutes": Metric("value"),
    # объём ПОЙМАННОГО (17.3): записи `archive_log` и байты файлов в них. Проверяет
    # `archive.capacity` при каждой записи события
    "archive_entries": Metric("state", "archive_full"),
    "archive_media_bytes": Metric("state", "archive_full"),
    # срок хранения (17.3): значения плана, их читает очистка (`limit_for`)
    "retention_days": Metric("value"),
    "retention_media_days": Metric("value"),
}

MB = 1024 * 1024

# Не названное — без лимита. Срок файлов не больше срока записей (см. `retention`).
DEFAULTS: dict[str, dict[str, int | None]] = {
    "free": {
        "mirrors": 1,
        "linkscan_checks_day": 50,
        "watched_people": 3,
        "watch_interval_minutes": 60,
        "archive_groups": 3,
        "archive_entries": 300,
        "archive_media_bytes": 100 * MB,
        "retention_days": 14,
        "retention_media_days": 14,
    },
    # платные тарифы (задача 26): стартовые значения, правятся env `PLAN_LIMITS_PRO|MAX`.
    # Файлы лежат в БД, поэтому объёмы осторожные: сверять с размером Neon
    "pro": {
        "mirrors": 1,
        "linkscan_checks_day": 300,
        "watched_people": 15,
        "watch_interval_minutes": 15,
        "archive_groups": 15,
        "archive_entries": 3000,
        "archive_media_bytes": 300 * MB,
        "retention_days": 60,
        "retention_media_days": 30,
    },
    "max": {
        "mirrors": 1,
        "linkscan_checks_day": 1000,
        "watched_people": 50,
        "watch_interval_minutes": 1,
        "archive_groups": 50,
        "archive_entries": 20000,
        "archive_media_bytes": 1024 * MB,
        "retention_days": 180,
        "retention_media_days": 90,
    },
}

WINDOW_SECONDS = 86400

# снимок `plan_limits`: (тариф, метрика) → значение (None — без лимита). Обновляет
# `limits.service.refresh_db_limits`; `limit_for` синхронный, поэтому читает снимок
_db_limits: dict[tuple[str, str], int | None] = {}


def set_db_limits(rows: dict[tuple[str, str], int | None]) -> None:
    global _db_limits
    _db_limits = rows


def base_limit(plan: str, metric: str) -> int | None:
    """Значение без таблицы БД (env > код): «что вернётся, если строку убрать»."""
    plan = plan if plan in PLAN_NAMES else "free"
    overrides = _parse(getattr(settings, f"PLAN_LIMITS_{plan.upper()}"))
    if metric in overrides:
        return overrides[metric]
    return DEFAULTS[plan].get(metric)


@lru_cache(maxsize=16)
def _parse(raw: str) -> dict[str, int | None]:
    """Разбор `метрика=число,…`. Опечатку в имени или числе логируем, а не глотаем."""
    out: dict[str, int | None] = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        name, _, value = part.partition("=")
        try:
            number = int(value)
        except ValueError:
            number = None
        if name.strip() not in METRICS or number is None:
            logger.warning("PLAN_LIMITS: пропущено %r", part)
            continue
        out[name.strip()] = None if number < 0 else number
    return out


@lru_cache(maxsize=4)
def _ids(raw: str) -> frozenset[int]:
    return frozenset(int(p) for p in raw.split(",") if p.strip().isdigit())


def admin_ids() -> frozenset[int]:
    return _ids(settings.ADMIN_USER_IDS)


def limit_for(plan: str, metric: str) -> int | None:
    """Лимит метрики на плане. KeyError для метрики вне `METRICS` (опечатка в коде)."""
    if metric not in METRICS:
        raise KeyError(metric)
    if plan == ADMIN:
        return None
    plan = plan if plan in PLAN_NAMES else "free"
    if (plan, metric) in _db_limits:
        return _db_limits[(plan, metric)]
    return base_limit(plan, metric)


def period_start(metric: str, now: int) -> int | None:
    """Начало окна счётчика (сутки по UTC); None — метрика не оконная."""
    if METRICS[metric].kind != "window":
        return None
    return now - now % WINDOW_SECONDS


def retention(plan: str) -> tuple[int | None, int | None]:
    """(дни хранения записей, дни хранения файлов); None — без срока. Файлы не живут
    дольше текста: у них внутри записи нет собственной жизни."""
    text = limit_for(plan, "retention_days")
    media = limit_for(plan, "retention_media_days")
    if text is not None and (media is None or media > text):
        media = text
    return text, media


# порядок тарифов от младшего к старшему: «с какого тарифа доступно»
PLAN_ORDER = ("free", "pro", "max")
PERIODS = ("day", "week", "month")


def window_start(period: str, now: int) -> int:
    """Начало окна квоты (UTC): сутки, неделя с понедельника или календарный месяц."""
    if period == "month":
        moment = datetime.fromtimestamp(now, UTC)
        return int(moment.replace(day=1, hour=0, minute=0, second=0).timestamp())
    day = now // WINDOW_SECONDS
    if period == "week":
        day -= (day + 3) % 7  # 1970-01-01 — четверг
    return day * WINDOW_SECONDS
