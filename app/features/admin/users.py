"""Чтение для панели: поиск, список, карточка, сводка. Только метаданные и счётчики:
alerts — коды без `details`, архив и сообщения не читаются вообще (тест слоёв это держит).
"""

import time
from datetime import UTC, date, datetime, timedelta

from tortoise.expressions import Q

from app.features.admin import gate
from app.features.admin.models import (
    AdminAudit,
    AdminUser,
    Ban,
    UserDaily,
    UserFreeze,
    UserLabel,
    UserNote,
    UserWarn,
)
from app.features.admin.roles import ROOT, role_of, root_ids
from app.features.limits import queries as limit_queries
from app.features.menu.models import BotUser
from app.features.security import service as security_service
from app.features.stats import platform as platform_stats

PAGE = 30


def _ts(value: datetime | None) -> int | None:
    return int(value.timestamp()) if value else None


def _today() -> date:
    return datetime.now(UTC).date()


async def resolve(query: str) -> int | None:
    """id или @username → user_id (только из `bot_users`: кто уже писал боту)."""
    query = query.strip().lstrip("@").lower()
    if not query:
        return None
    if query.isdigit():
        found = await BotUser.filter(user_id=int(query)).exists()
        return int(query) if found else None
    rows = await BotUser.filter(username=query).values_list("user_id", flat=True)
    return rows[0] if rows else None


async def listing(
    *,
    q: str | None = None,
    banned: bool | None = None,
    label: str | None = None,
    source: str | None = None,
    plan: str | None = None,
    active_days: int | None = None,
    offset: int = 0,
    limit: int = PAGE,
) -> dict:
    qs = BotUser.all()
    if q:
        term = q.strip().lstrip("@").lower()
        cond = Q(username__icontains=term) | Q(name__icontains=term)
        if term.isdigit():
            cond |= Q(user_id=int(term))
        qs = qs.filter(cond)
    if banned is not None:
        qs = qs.filter(banned=banned)
    if source:
        qs = qs.filter(source=source)
    if label:
        ids = await UserLabel.filter(label=label).values_list("user_id", flat=True)
        qs = qs.filter(user_id__in=ids)
    if plan:
        from app.features.limits.models import OwnerPlan

        paid = await OwnerPlan.filter(
            plan=plan if plan != "free" else "-", expires_at__gt=int(time.time())
        ).values_list("owner_id", flat=True)
        if plan == "free":
            all_paid = await OwnerPlan.filter(
                expires_at__gt=int(time.time())
            ).values_list("owner_id", flat=True)
            qs = qs.exclude(user_id__in=all_paid)
        else:
            qs = qs.filter(user_id__in=paid)
    if active_days:
        qs = qs.filter(last_seen__gte=datetime.now(UTC) - timedelta(days=active_days))
    total = await qs.count()
    rows = await qs.order_by("-last_seen").offset(offset).limit(limit).values()
    labels: dict[int, list[str]] = {}
    for r in await UserLabel.filter(user_id__in=[r["user_id"] for r in rows]).values(
        "user_id", "label"
    ):
        labels.setdefault(r["user_id"], []).append(r["label"])
    return {
        "total": total,
        "items": [
            {
                "user_id": r["user_id"],
                "username": r["username"],
                "name": r["name"],
                "first_seen": _ts(r["first_seen"]),
                "last_seen": _ts(r["last_seen"]),
                "source": r["source"],
                "banned": r["banned"],
                "labels": sorted(labels.get(r["user_id"], [])),
            }
            for r in rows
        ],
    }


async def card(user_id: int) -> dict | None:
    """Карточка пользователя. None — такого нет в `bot_users`."""
    from app.features.alerts.models import Alert
    from app.features.limits.overview import overview
    from app.features.mirror.manager import mirror_manager
    from app.features.mirror.queries import get_mirror
    from app.features.userbot import queries as userbot_queries
    from db.models.connection import Connection
    from db.models.user_locale import UserLocale

    user = await BotUser.filter(user_id=user_id).first().values()
    if not user:
        return None
    now = time.time()
    bans = await Ban.filter(user_id=user_id).order_by("-id").limit(5).values()
    note = await UserNote.filter(user_id=user_id).first()
    plan = await overview(user_id)
    connection = (
        await Connection.filter(owner_id=user_id).order_by("-created_at").first()
    )
    mirror = await get_mirror(user_id)
    userbot = await userbot_queries.get_info(user_id)
    freeze = (await gate.active_freezes()).get(user_id)
    freeze_row = (
        await UserFreeze.filter(user_id=user_id, lifted_at=None).order_by("-id").first()
        if freeze
        else None
    )
    risk, risk_events = await security_service.events_view(user_id)
    locale = await UserLocale.filter(owner_id=user_id).first()
    active_days = await UserDaily.filter(
        user_id=user_id, day__gte=_today() - timedelta(days=29)
    ).count()
    return {
        "user_id": user_id,
        "username": user["username"],
        "name": user["name"],
        "role": await role_of(user_id),
        "first_seen": _ts(user["first_seen"]),
        "last_seen": _ts(user["last_seen"]),
        "source": user["source"],
        "locale": locale.locale if locale else None,
        "banned": user["banned"],
        "freeze": (
            None
            if freeze_row is None
            else {
                "reason": freeze_row.reason,
                "until": freeze["until"],
                "auto": freeze_row.auto,
                "by": freeze_row.by,
            }
        ),
        # оценка риска и список событий, давших её (только виды и счётчики)
        "security": {"score": risk, "events": risk_events},
        "bans": [
            {
                "id": b["id"],
                "reason": b["reason"],
                "until": b["until"],
                "by": b["by"],
                "created_at": _ts(b["created_at"]),
                "lifted": b["lifted_at"] is not None,
                "active": b["lifted_at"] is None
                and (b["until"] is None or b["until"] > now),
            }
            for b in bans
        ],
        "warnings": [
            {
                "id": w["id"],
                "reason": w["reason"],
                "by": w["by"],
                "created_at": _ts(w["created_at"]),
            }
            for w in await UserWarn.filter(user_id=user_id)
            .order_by("-id")
            .limit(10)
            .values()
        ],
        "labels": sorted(
            await UserLabel.filter(user_id=user_id).values_list("label", flat=True)
        ),
        "note": note.note if note else None,
        "plan": {k: plan[k] for k in ("plan", "source", "expires_at")},
        "limits": plan["limits"],
        "connections": {
            "business": (
                None
                if connection is None
                else {
                    "enabled": connection.is_enabled,
                    "since": _ts(connection.created_at),
                }
            ),
            "userbot": (
                None
                if userbot is None
                else {"status": userbot["status"], "connected": userbot["connected"]}
            ),
            "mirror": (
                None
                if mirror is None
                else {
                    "username": mirror["bot_username"],
                    "running": mirror_manager.is_running(user_id),
                }
            ),
        },
        # только коды и счётчики: `details` зашифрованы и панели не нужны
        "alerts": [
            {"code": a["code"], "count": a["count"], "last_at": a["last_at"]}
            for a in await Alert.filter(owner_id=user_id)
            .order_by("-last_at")
            .limit(20)
            .values("code", "count", "last_at")
        ],
        "active_days_30": active_days,
        "audit": await audit_log(target=user_id, limit=10),
    }


async def audit_log(
    *,
    actor: int | None = None,
    target: int | None = None,
    action: str | None = None,
    offset: int = 0,
    limit: int = PAGE,
) -> list[dict]:
    qs = AdminAudit.all()
    if actor:
        qs = qs.filter(actor_id=actor)
    if target:
        qs = qs.filter(target_id=target)
    if action:
        qs = qs.filter(action=action)
    rows = await qs.order_by("-id").offset(offset).limit(limit).values()
    return [
        {
            "id": r["id"],
            "actor_id": r["actor_id"],
            "action": r["action"],
            "target_id": r["target_id"],
            "details": r["details"],
            "created_at": _ts(r["created_at"]),
        }
        for r in rows
    ]


async def admins() -> list[dict]:
    rows = await AdminUser.all().values()
    names = {
        r["user_id"]: r
        for r in await BotUser.filter(
            user_id__in=[*(r["user_id"] for r in rows), *root_ids()]
        ).values("user_id", "username", "name")
    }

    def item(user_id: int, role: str, added_by: int | None, created: datetime | None):
        who = names.get(user_id, {})
        return {
            "user_id": user_id,
            "role": role,
            "username": who.get("username"),
            "name": who.get("name"),
            "added_by": added_by,
            "created_at": _ts(created),
        }

    return [item(i, ROOT, None, None) for i in sorted(root_ids())] + [
        item(r["user_id"], r["role"], r["added_by"], r["created_at"]) for r in rows
    ]


async def overview() -> dict:
    """Сводка: пользователи, активность (по `user_daily`), баны."""
    today = _today()
    start = datetime.now(UTC) - timedelta(hours=24)

    async def active(days: int) -> int:
        since = today - timedelta(days=days - 1)
        return len(
            set(
                await UserDaily.filter(day__gte=since).values_list("user_id", flat=True)
            )
        )

    now = time.time()
    bans = await Ban.filter(lifted_at=None).values("until")
    platform = await platform_stats.breakdown()  # кэш на минуту
    plans = await limit_queries.active_plan_counts(int(now))
    return {
        "business": platform["connections"]["business"],
        "paid_pro": plans.get("pro", 0),
        "paid_max": plans.get("max", 0),
        "archive_entries": platform["archive"]["entries"],
        "archive_bytes": platform["archive"]["media_bytes"],
        "users": await BotUser.all().count(),
        "new_24h": await BotUser.filter(first_seen__gte=start).count(),
        "dau": await active(1),
        "wau": await active(7),
        "mau": await active(30),
        "banned": sum(1 for b in bans if b["until"] is None or b["until"] > now),
    }
