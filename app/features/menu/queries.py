from datetime import datetime

from tortoise.exceptions import IntegrityError

from app.features.menu.models import BotAsset, BotUser
from app.platform.ttl_cache import clear_all
from db.models.connection import Connection


async def touch(
    user_id: int,
    now: datetime,
    *,
    username: str | None = None,
    name: str | None = None,
    profile: bool = False,
) -> bool:
    """Обновляет last_seen; строку НЕ создаёт (её создаёт `/start`). True — строка есть.
    С `profile=True` обновляет и публичные username/name (None — их нет у человека)."""
    values: dict = {
        "last_seen": now,
        "bot_blocked_at": None,
    }  # написал — значит не блокирует
    if profile or username or name:
        values["username"] = username.lower()[:32] if username else None
        values["name"] = name[:64] if name else None
    return bool(await BotUser.filter(user_id=user_id).update(**values))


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


async def get_asset(bot_id: int, key: str, version: str) -> str | None:
    row = await BotAsset.filter(bot_id=bot_id, key=key, version=version).first()
    return row.file_id if row else None


async def save_asset(
    bot_id: int, key: str, version: str, kind: str, file_id: str
) -> None:
    await BotAsset.update_or_create(
        bot_id=bot_id,
        key=key,
        version=version,
        defaults={"kind": kind, "file_id": file_id},
    )
    # старые версии файла этого экрана больше не нужны
    await BotAsset.filter(bot_id=bot_id, key=key).exclude(version=version).delete()


async def drop_asset(bot_id: int, key: str, version: str) -> None:
    await BotAsset.filter(bot_id=bot_id, key=key, version=version).delete()


async def set_reply_kb(user_id: int, enabled: bool) -> None:
    await BotUser.filter(user_id=user_id).update(reply_kb=enabled)


async def reset_consent(user_id: int) -> None:
    """Забывает согласие (режим тестирования администратора). `source` и `start_arg`
    не трогаем: это аналитика, она пишется один раз при создании строки."""
    await BotUser.filter(user_id=user_id).update(consent_version=None, consent_at=None)
    clear_all()  # снимок часов и спящие циклы должны увидеть это сразу


async def set_promo_opt_out(user_id: int, when: datetime | None) -> None:
    await BotUser.filter(user_id=user_id).update(promo_opt_out_at=when)
