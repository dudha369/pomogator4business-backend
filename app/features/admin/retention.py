"""Очистка админ-таблиц: журнал по сроку, активность по дням, флаг `banned` после истёкших банов."""

from datetime import UTC, datetime, timedelta

from app.features.admin import test_state
from app.features.admin.gate import active_bans
from app.features.admin.models import AdminAudit, Ban, UserDaily
from app.features.menu.models import BotUser
from app.platform.retention import retention_task
from app.platform.ttl_cache import clear_all
from config import settings


@retention_task("admin_audit_purged")
async def purge_audit(now):
    if settings.ADMIN_AUDIT_RETENTION_DAYS <= 0:
        return None  # 0 — хранить вечно
    cutoff = datetime.fromtimestamp(now, UTC) - timedelta(
        days=settings.ADMIN_AUDIT_RETENTION_DAYS
    )
    return await AdminAudit.filter(created_at__lt=cutoff).delete()


@retention_task("user_daily_purged")
async def purge_daily(now):
    cutoff = datetime.fromtimestamp(now, UTC).date() - timedelta(
        days=settings.USER_DAILY_RETENTION_DAYS
    )
    return await UserDaily.filter(day__lt=cutoff).delete()


@retention_task("bans_expired")
async def sync_expired_bans(now):
    """Баны с вышедшим сроком закрываются, флаг `bot_users.banned` снимается. Решения о доступе
    принимаются по сроку напрямую (`gate.active_bans`), задача лишь держит данные чистыми.
    """
    clear_all()
    active = set(await active_bans())
    stale = [
        user_id
        for user_id in await BotUser.filter(banned=True).values_list(
            "user_id", flat=True
        )
        if user_id not in active
    ]
    if stale:
        await BotUser.filter(user_id__in=stale).update(banned=False)
        await Ban.filter(user_id__in=stale, lifted_at=None).update(
            lifted_at=datetime.fromtimestamp(now, UTC)
        )
    return len(stale)


@retention_task("admin_test_expired")
async def purge_test_state(now):
    """Строки режима тестирования с вышедшим сроком (подмена тарифа и имитация)."""
    return await test_state.purge_expired(int(now))


@retention_task("command_usage_purged")
async def purge_usage(now):
    from app.features.admin.models import CommandUsageDaily

    cutoff = datetime.fromtimestamp(now, UTC).date() - timedelta(days=180)
    return await CommandUsageDaily.filter(day__lt=cutoff).delete()


@retention_task("admin_monitor")
async def monitor(now):
    from app.features.admin import tools

    return await tools.monitor()
