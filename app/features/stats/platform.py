"""Статистика платформы для администратора (задача 30): только агрегаты и счётчики,
содержимое переписок не читается. Лежит в `stats`, а не в `admin`: слою админки запрещено
касаться таблиц архива, а воронке нужен факт «есть пойманное событие».

Тяжёлые выборки ограничены окном и кэшируются на минуту (`_cached`)."""

import time
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta

from app.features.admin.models import CommandUsageDaily, UserDaily
from app.features.archive import queries as archive_queries
from app.features.billing import reports
from app.features.billing.models import Payment
from app.features.menu.models import BotUser
from app.features.mirror.models import MirrorBot
from app.features.userbot.models import UserbotSession
from db.models.connection import Connection
from db.models.user_locale import UserLocale

_ROW_CAP = 300_000
_cache: dict[str, tuple[float, object]] = {}


async def _cached(key: str, factory, ttl: int = 60):
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    value = await factory()
    _cache[key] = (time.monotonic() + ttl, value)
    return value


def clear_cache() -> None:
    _cache.clear()


def _today() -> date:
    return datetime.now(UTC).date()


async def activity(days: int = 30) -> dict:
    """DAU по дням, WAU/MAU, новые по дням, удержание D1/D7/D30 по когортам."""

    async def build() -> dict:
        today = _today()
        since = today - timedelta(days=max(days, 31) + 30)
        pairs = (
            await UserDaily.filter(day__gte=since)
            .limit(_ROW_CAP)
            .values_list("user_id", "day")
        )
        seen: dict[date, set[int]] = defaultdict(set)
        for user_id, day in pairs:
            seen[day].add(user_id)
        span = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
        users = await BotUser.filter(
            first_seen__gte=datetime.combine(
                today - timedelta(days=days + 30), datetime.min.time(), UTC
            )
        ).values_list("user_id", "first_seen")
        new_by_day: Counter = Counter()
        cohort: dict[date, set[int]] = defaultdict(set)
        for user_id, first in users:
            cohort[first.date()].add(user_id)
            new_by_day[first.date()] += 1

        def window(n: int) -> int:
            return len(
                set().union(*(seen[today - timedelta(days=i)] for i in range(n)))
            )

        def retained(offset: int) -> float | None:
            # когорты, у которых уже прошёл offset дней; доля вернувшихся ровно в этот день
            total = back = 0
            for day, ids in cohort.items():
                if day + timedelta(days=offset) > today:
                    continue
                total += len(ids)
                back += len(ids & seen[day + timedelta(days=offset)])
            return round(back / total, 3) if total else None

        return {
            "dau": window(1),
            "wau": window(7),
            "mau": window(30),
            "series": [
                {"day": d.isoformat(), "dau": len(seen[d]), "new": new_by_day[d]}
                for d in span
            ],
            "retention": {"d1": retained(1), "d7": retained(7), "d30": retained(30)},
        }

    return await _cached(f"activity:{days}", build)


async def funnel(days: int = 30) -> dict:
    """/start → бизнес-подключение → первое пойманное событие → платёж."""

    async def build() -> dict:
        since_dt = datetime.now(UTC) - timedelta(days=days)
        started = set(
            await BotUser.filter(first_seen__gte=since_dt).values_list(
                "user_id", flat=True
            )
        )
        conns = await Connection.filter(owner_id__in=started).values_list(
            "owner_id", "connection_id"
        )
        connected = {o for o, _ in conns}
        with_events = await archive_queries.connections_with_events()
        caught = {o for o, c in conns if c in with_events}
        paid = set(
            await Payment.filter(owner_id__in=started, status="paid").values_list(
                "owner_id", flat=True
            )
        )
        return {
            "started": len(started),
            "connected": len(connected),
            "caught": len(caught),
            "paid": len(paid),
        }

    return await _cached(f"funnel:{days}", build)


async def breakdown() -> dict:
    """Источники, языки, часовые пояса, подключения, объём архива."""

    async def build() -> dict:
        sources = Counter(await BotUser.all().values_list("source", flat=True))
        locales = Counter(await UserLocale.all().values_list("locale", flat=True))
        zones = Counter(
            z or f"UTC{m / 60:+g}"
            for z, m in await UserLocale.all().values_list(
                "timezone", "timezone_offset_minutes"
            )
        )
        entries, size = await archive_queries.totals()
        return {
            "sources": [
                {"name": k or "—", "count": v} for k, v in sources.most_common(10)
            ],
            "locales": [{"name": k, "count": v} for k, v in locales.most_common(10)],
            "timezones": [{"name": k, "count": v} for k, v in zones.most_common(10)],
            "users": await BotUser.all().count(),
            "connections": {
                "business": await Connection.filter(is_enabled=True).count(),
                "userbot": await UserbotSession.filter(status="active").count(),
                "mirrors": await MirrorBot.all().count(),
            },
            "archive": {"entries": entries, "media_bytes": size},
        }

    return await _cached("breakdown", build)


async def commands(days: int = 30, limit: int = 20) -> list[dict]:
    """Популярность команд и ошибки (имя и счётчик, без содержимого)."""

    async def build() -> list[dict]:
        since = _today() - timedelta(days=days)
        total: Counter = Counter()
        errors: Counter = Counter()
        for command, count, err in await CommandUsageDaily.filter(
            day__gte=since
        ).values_list("command", "count", "errors"):
            total[command] += count
            errors[command] += err
        return [
            {"command": c, "count": n, "errors": errors[c]}
            for c, n in total.most_common(limit)
        ]

    return await _cached(f"commands:{days}", build)


async def money(days: int = 30) -> dict:
    """Stars, возвраты, конверсия в оплату — по платежам за период."""
    summary = await reports.summary(int(time.time()) - days * 86400)
    payers = len(
        set(
            await Payment.filter(
                created_at__gte=int(time.time()) - days * 86400, status="paid"
            ).values_list("owner_id", flat=True)
        )
    )
    return {**summary, "payers": payers}
