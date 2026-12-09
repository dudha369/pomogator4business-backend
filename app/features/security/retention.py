"""Очистка: сигналы по сроку, закрытые заморозки и старые жалобы."""

from datetime import UTC, datetime, timedelta

from app.features.security.models import SecurityComplaint, SecurityEvent
from app.platform.retention import retention_task
from config import settings


@retention_task("security_events_purged")
async def purge_events(now):
    if settings.SECURITY_EVENTS_RETENTION_DAYS <= 0:
        return None
    cutoff = datetime.fromtimestamp(now, UTC) - timedelta(
        days=settings.SECURITY_EVENTS_RETENTION_DAYS
    )
    removed = await SecurityEvent.filter(created_at__lt=cutoff).delete()
    removed += await SecurityComplaint.filter(created_at__lt=cutoff).delete()
    return removed


@retention_task("freezes_closed")
async def close_expired_freezes(now):
    """Заморозки с вышедшим сроком закрываются (решения о доступе идут по сроку напрямую,
    `gate.active_freezes`; задача держит данные чистыми и список «действующих» коротким).
    """
    from app.features.admin.models import UserFreeze

    return await UserFreeze.filter(lifted_at=None, until__lt=int(now)).update(
        lifted_at=datetime.fromtimestamp(now, UTC)
    )
