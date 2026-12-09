"""Очистка рассылок (задача 31): получатели и нажатия — `BROADCAST_DELIVERY_RETENTION_DAYS`
суток, сами рассылки (счётчики) — `BROADCAST_RETENTION_DAYS`."""

from datetime import UTC, datetime, timedelta

from app.features.broadcast.models import Broadcast, BroadcastClick, BroadcastDelivery
from app.platform.retention import retention_task
from config import settings


@retention_task("broadcast_deliveries_purged")
async def purge_deliveries(now: float) -> int | None:
    days = settings.BROADCAST_DELIVERY_RETENTION_DAYS
    if days <= 0:
        return None
    cut = datetime.fromtimestamp(now, UTC) - timedelta(days=days)
    old = await Broadcast.filter(status__in=("done", "cancelled"), finished_at__lt=cut)
    removed = 0
    for row in old:
        # итоги нажатий переносим в строку рассылки, пока не стёрли сами нажатия
        counts: dict[str, int] = dict(row.clicks or {})
        for btn in await BroadcastClick.filter(broadcast_id=row.id).values_list(
            "btn", flat=True
        ):
            counts[str(btn)] = counts.get(str(btn), 0) + 1
        if counts != (row.clicks or {}):
            await Broadcast.filter(id=row.id).update(clicks=counts)
        await BroadcastClick.filter(broadcast_id=row.id).delete()
        removed += await BroadcastDelivery.filter(broadcast_id=row.id).delete()
    return removed


@retention_task("broadcasts_purged")
async def purge_broadcasts(now: float) -> int | None:
    days = settings.BROADCAST_RETENTION_DAYS
    if days <= 0:
        return None
    cut = datetime.fromtimestamp(now, UTC) - timedelta(days=days)
    return await Broadcast.filter(
        status__in=("done", "cancelled", "draft"), created_at__lt=cut
    ).delete()
