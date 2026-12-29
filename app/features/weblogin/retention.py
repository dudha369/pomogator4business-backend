from app.features.weblogin import service
from app.platform.retention import retention_task


@retention_task("web_sessions_expired")
async def expire(now):
    return await service.purge(int(now))
