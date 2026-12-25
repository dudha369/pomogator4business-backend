from app.features.watch.queries import purge_changes
from app.platform.retention import DAY, retention_task
from config import settings


@retention_task("profile_changes_expired")
async def expire_changes(now):
    if settings.WATCH_HISTORY_DAYS <= 0:
        return None
    return await purge_changes(now - settings.WATCH_HISTORY_DAYS * DAY)
