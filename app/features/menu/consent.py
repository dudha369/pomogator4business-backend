"""Жёсткое согласие (задача 42б): без принятых условий текущей версии не работают команды,
меню, мини-приложение, фоновые функции владельца, и архив не пишется.

Модуль лёгкий (только `bot_users`): его читают `admin.gate`, `admin.middleware`,
`history.rules`, `platform.api.deps` и сегменты рассылок. Без aiogram."""

from app.features.menu.models import BotUser
from app.platform.ttl_cache import cached
from config import settings

# поднять при изменении условий или политики: согласие спросят заново, а до него бот стоит
CONSENT_VERSION = 2


@cached("bot_users")
async def _accepted_version(user_id: int) -> int:
    rows = await BotUser.filter(user_id=user_id).values_list(
        "consent_version", flat=True
    )
    return (rows[0] if rows else None) or 0


async def has_consent(user_id: int) -> bool:
    """Принял ли условия текущей версии. `CONSENT_GATE=false` — аварийно «да» для всех."""
    if not settings.CONSENT_GATE:
        return True
    return await _accepted_version(user_id) >= CONSENT_VERSION
