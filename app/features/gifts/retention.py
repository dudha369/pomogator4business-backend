"""Очистка форм апдейтов про подарки: `GIFT_SHAPES_RETENTION_DAYS` суток с последней встречи."""

from datetime import UTC, datetime, timedelta

from app.features.gifts import queries
from app.platform.retention import retention_task
from config import settings


@retention_task("gift_shapes_purged")
async def purge_shapes(now: float) -> int | None:
    days = settings.GIFT_SHAPES_RETENTION_DAYS
    if days <= 0:
        return None
    return await queries.purge_older_than(
        datetime.fromtimestamp(now, UTC) - timedelta(days=days)
    )
