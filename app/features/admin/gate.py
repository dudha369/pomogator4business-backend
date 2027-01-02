"""Единая точка решений «можно ли этому пользователю/владельцу сейчас». Без aiogram.

Используют: middleware бота (`admin/middleware.py`), `require_user` (REST), фоновые циклы,
менеджеры юзербота и зеркал, kill-switch функций. Чтения кэшируются и сбрасываются записью в таблицу."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime

from app.features.admin import flags
from app.features.admin.models import Ban, UserFreeze, UserLabel
from app.features.admin.roles import is_staff
from app.features.menu.consent import has_consent
from app.platform.api.errors import ApiErrorCode, api_error
from app.platform.ttl_cache import cached

BETA = "beta"


@dataclass(frozen=True)
class Block:
    code: str  # banned | frozen | maintenance | not_allowed | feature_disabled
    message: str | None = None  # причина бана, текст перерыва, причина выключения
    until: int | None = None


@cached("bans")
async def _open_bans() -> list[dict]:
    return await Ban.filter(lifted_at=None).values("user_id", "reason", "until")


async def active_bans() -> dict[int, dict]:
    """user_id → {reason, until} по всем действующим банам (их единицы). Срок
    проверяется при каждом вызове: кэш живёт долго."""
    now = time.time()
    return {
        r["user_id"]: r
        for r in await _open_bans()
        if r["until"] is None or r["until"] > now
    }


@cached("user_freezes")
async def _open_freezes() -> list[dict]:
    return await UserFreeze.filter(lifted_at=None).values("user_id", "reason", "until")


async def active_freezes() -> dict[int, dict]:
    """user_id → {reason, until} по действующим заморозкам (как `active_bans`)."""
    now = time.time()
    return {r["user_id"]: r for r in await _open_freezes() if r["until"] > now}


@cached("user_labels")
async def labels_of(user_id: int) -> frozenset[str]:
    return frozenset(
        await UserLabel.filter(user_id=user_id).values_list("label", flat=True)
    )


async def ban_of(user_id: int) -> Block | None:
    row = (await active_bans()).get(user_id)
    if row is None:
        return None
    return Block("banned", row["reason"], row["until"])


async def freeze_of(user_id: int) -> Block | None:
    """Заморозка: команды и мини-приложение закрыты, архив продолжает писаться."""
    row = (await active_freezes()).get(user_id)
    if row is None:
        return None
    return Block("frozen", row["reason"], row["until"])


async def user_block(user_id: int, *, guest: bool = False) -> Block | None:
    """Для личных сообщений боту и мини-приложения. Персонал проходит всегда.
    `guest` — нажатие в игре: соперник не регистрируется, режим доступа его не касается."""
    if await is_staff(user_id):
        return None
    if block := await ban_of(user_id):
        return block
    if block := await freeze_of(user_id):
        return block
    maintenance = await flags.maintenance()
    if maintenance and maintenance.active:
        return Block("maintenance", maintenance.text, maintenance.until)
    if guest:
        return None
    access = await flags.access()
    if access["mode"] == "admins" or (
        access["mode"] == "beta" and BETA not in await labels_of(user_id)
    ):
        return Block("not_allowed")
    return None


async def paused(owner_id: int) -> bool:
    """Фоновые «ответы» владельцу (часы, напоминания, отложенные, зеркало): забанен,
    заморожен, не принял условия или идёт перерыв. Запись архива при заморозке и перерыве
    это не останавливает (без согласия архив стоит сам: `history.rules.should_archive`)."""
    if owner_id in await active_bans() or owner_id in await active_freezes():
        return True
    if not await has_consent(owner_id):
        return True
    maintenance = await flags.maintenance()
    return bool(maintenance and maintenance.active and not await is_staff(owner_id))


async def next_change_at(now: float | None = None) -> float | None:
    """Ближайший момент, когда `paused` может измениться САМО (кончился бан или заморозка,
    начался или закончился перерыв). Нужен кэшам, которые живут дольше обычных 5 секунд."""
    now = time.time() if now is None else now
    moments = [
        row["until"]
        for rows in (await active_bans(), await active_freezes())
        for row in rows.values()
        if row["until"] is not None
    ]
    maintenance = await flags.maintenance(now)
    if maintenance:
        moments += [m for m in (maintenance.starts_at, maintenance.until) if m]
    future = [m for m in moments if m > now]
    return min(future) if future else None


async def feature_block(name: str, user_id: int) -> Block | None:
    """Kill-switch функции: выкл для всех, либо только для персонала и метки beta."""
    state = await flags.feature(name)
    if state["mode"] == "on" or await is_staff(user_id):
        return None
    if state["mode"] == "list" and BETA in await labels_of(user_id):
        return None
    return Block("feature_disabled", state["reason"])


async def feature_on(name: str, user_id: int) -> bool:
    return await feature_block(name, user_id) is None


async def registration_closed() -> bool:
    """Исчерпан суточный лимит НОВЫХ пользователей (существующих не касается)."""
    limit = (await flags.access())["new_per_day"]
    if not limit:
        return False
    from app.features.menu.models import BotUser

    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return await BotUser.filter(first_seen__gte=start).count() >= limit


def block_error(block: Block):
    """Ошибка REST для блокировки: код и поля (`until`, `message`) читает фронтенд."""
    if block.code == "banned":
        return api_error(
            403, ApiErrorCode.banned, message=block.message, until=block.until
        )
    if block.code == "frozen":
        return api_error(
            403, ApiErrorCode.frozen, message=block.message, until=block.until
        )
    if block.code == "maintenance":
        return api_error(
            503,
            ApiErrorCode.maintenance,
            message=block.message,
            until=block.until,
            reason="maintenance_mode",  # прежний фронтенд читал причину
        )
    if block.code == "feature_disabled":
        return api_error(403, ApiErrorCode.feature_disabled, message=block.message)
    return api_error(403, ApiErrorCode.not_allowed, message=block.message)
