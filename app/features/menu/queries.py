from datetime import datetime

from tortoise.exceptions import IntegrityError

from app.features.menu.models import BotUser
from db.models.connection import Connection


async def touch(user_id: int, now: datetime) -> bool:
    """Обновляет last_seen; строку НЕ создаёт (её создаёт `/start`). True — строка есть."""
    return bool(await BotUser.filter(user_id=user_id).update(last_seen=now))


async def register(
    user_id: int,
    now: datetime,
    source: str | None = None,
    start_arg: str | None = None,
) -> bool:
    """Создаёт строку (источник — только при создании) или обновляет last_seen.
    True — строка создана сейчас."""
    if await touch(user_id, now):
        return False
    try:
        await BotUser.create(
            user_id=user_id, last_seen=now, source=source, start_arg=start_arg
        )
    except IntegrityError:  # гонка с параллельным /start
        await touch(user_id, now)
        return False
    return True


async def get_user(user_id: int) -> dict | None:
    rows = await BotUser.filter(user_id=user_id).values()
    return rows[0] if rows else None


async def save_consent(user_id: int, version: int, now: datetime) -> None:
    await BotUser.filter(user_id=user_id).update(
        consent_version=version, consent_at=now
    )


async def latest_connection(owner_id: int) -> dict | None:
    """Бизнес-подключение владельца: включённое, иначе самое свежее (отключённое)."""
    rows = (
        await Connection.filter(owner_id=owner_id)
        .order_by("-is_enabled", "-created_at")
        .limit(1)
        .values()
    )
    return rows[0] if rows else None
