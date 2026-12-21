"""Изменяющие действия админ-панели. Без aiogram: бот и REST вызывают одни и те же функции.

Правила: роль проверяется свежо (мимо кэша) на КАЖДОМ действии; действие и строка журнала
пишутся в одной транзакции; root нельзя забанить и снять; персонал банить нельзя (сначала
снять роль). Содержимое переписок не читается и не пишется."""

import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from tortoise.transactions import in_transaction

from app.features.admin import flags
from app.features.admin.models import (
    AdminAudit,
    AdminUser,
    Ban,
    UserFreeze,
    UserLabel,
    UserNote,
    UserWarn,
)
from app.features.admin.roles import ASSIGNABLE, can, role_of, root_ids
from app.platform.ttl_cache import clear_all
from config import settings

LABELS = ("vip", "beta", "suspicious", "trusted")
MAX_TEXT = 500


class AdminError(Exception):
    """code: forbidden | self | staff_target | not_found | conflict | bad_request | rate_limited."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- события для уведомлений root (подключает `notify`, чтобы сервис остался без aiogram) -----

Emitter = Callable[..., Awaitable[None]]
_emitter: Emitter | None = None


def set_emitter(fn: Emitter | None) -> None:
    global _emitter
    _emitter = fn


async def _emit(kind: str, actor: int, **info) -> None:
    if _emitter is not None:
        await _emitter(kind, actor, **info)


# --- общее -------------------------------------------------------------------------------


async def _throttle(actor: int) -> None:
    """Не больше N изменяющих действий в минуту на администратора.

    Считаем по `admin_audit` (индекс по `actor_id`): журнал уже общий для всех процессов и
    переживает перезапуск, так что отдельного хранилища счётчика не нужно. Лимит мягкий:
    параллельные действия могут проскочить на единицы. Админ-действий единицы в минуту,
    поэтому один COUNT на действие ничего не стоит."""
    since = _now() - timedelta(seconds=60)
    recent = await AdminAudit.filter(actor_id=actor, created_at__gte=since).count()
    if recent >= settings.ADMIN_ACTIONS_PER_MINUTE:
        raise AdminError("rate_limited")


async def authorize(actor: int, perm: str) -> str:
    role = await role_of(actor, fresh=True)
    if not can(role, perm):
        raise AdminError("forbidden")
    await _throttle(actor)
    return role


async def check_target(actor: int, target: int) -> None:
    if target == actor:
        raise AdminError("self")
    if await role_of(target, fresh=True) is not None:
        raise AdminError("staff_target")


def clean(text: str | None) -> str | None:
    text = (text or "").strip()
    if len(text) > MAX_TEXT:
        raise AdminError("bad_request")
    return text or None


async def audit(actor: int, action: str, target: int | None = None, **details) -> None:
    await AdminAudit.create(
        actor_id=actor, action=action, target_id=target, details=details
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _wake_broadcast() -> None:
    from app.features.broadcast import wake

    wake.nudge()  # включили «рассылки»: воркер спал до страховочного таймера


def _wake_userbot() -> None:
    from app.features.userbot.manager import manager

    manager.nudge()


# --- баны и предупреждения -----------------------------------------------------------------


async def ban(actor: int, target: int, *, reason: str | None, until: int | None) -> int:
    """Бан (until=None — навсегда). Возвращает id записи. Данные пользователя не удаляются."""
    await authorize(actor, "ban")
    await check_target(actor, target)
    reason = clean(reason)
    if until is not None and until <= time.time():
        raise AdminError("bad_request")
    async with in_transaction():
        await Ban.filter(user_id=target, lifted_at=None).update(
            lifted_at=_now(), lifted_by=actor
        )
        row = await Ban.create(user_id=target, reason=reason, until=until, by=actor)
        await _set_banned_flag([target], True)
        await audit(actor, "ban", target, reason=reason, until=until)
    clear_all()
    _wake_userbot()
    return row.id


async def unban(actor: int, target: int) -> int:
    """Снимает действующие баны; число снятых. Нет бана — not_found."""
    await authorize(actor, "unban")
    async with in_transaction():
        count = await Ban.filter(user_id=target, lifted_at=None).update(
            lifted_at=_now(), lifted_by=actor
        )
        if not count:
            raise AdminError("not_found")
        await _set_banned_flag([target], False)
        await audit(actor, "unban", target)
    clear_all()
    _wake_userbot()
    return count


async def amnesty(actor: int) -> int:
    """Амнистия: снимает ВСЕ действующие баны. Возвращает число разбаненных людей."""
    await authorize(actor, "amnesty")
    async with in_transaction():
        rows = await Ban.filter(lifted_at=None).values("user_id", "until")
        now = time.time()
        people = sorted(
            {r["user_id"] for r in rows if r["until"] is None or r["until"] > now}
        )
        await Ban.filter(lifted_at=None).update(lifted_at=_now(), lifted_by=actor)
        await _set_banned_flag(people, False)
        await audit(actor, "amnesty", None, count=len(people))
    clear_all()
    _wake_userbot()
    await _emit("amnesty", actor, count=len(people))
    return len(people)


async def _set_banned_flag(user_ids: list[int], value: bool) -> None:
    from app.features.menu.models import BotUser

    if user_ids:
        await BotUser.filter(user_id__in=user_ids).update(banned=value)


async def warn(actor: int, target: int, reason: str | None) -> dict:
    """Предупреждение; после `ADMIN_WARN_LIMIT` предупреждений с последнего бана — автобан."""
    await authorize(actor, "warn")
    await check_target(actor, target)
    reason = clean(reason)
    auto = False
    async with in_transaction():
        await UserWarn.create(user_id=target, reason=reason, by=actor)
        last = await Ban.filter(user_id=target).order_by("-created_at").first()
        since = UserWarn.filter(user_id=target)
        if last:
            since = since.filter(created_at__gt=last.created_at)
        count = await since.count()
        await audit(actor, "warn", target, reason=reason, count=count)
        if count >= settings.ADMIN_WARN_LIMIT:
            until = int(time.time()) + settings.ADMIN_WARN_BAN_HOURS * 3600
            await Ban.filter(user_id=target, lifted_at=None).update(
                lifted_at=_now(), lifted_by=actor
            )
            await Ban.create(user_id=target, reason="warn_limit", until=until, by=actor)
            await _set_banned_flag([target], True)
            await audit(actor, "ban_auto", target, until=until, warnings=count)
            auto = True
    if auto:
        clear_all()
        _wake_userbot()
    return {"warnings": count, "auto_ban": auto}


# --- заметки и метки ---------------------------------------------------------------------


async def set_note(actor: int, target: int, note: str | None) -> None:
    await authorize(actor, "note")
    note = clean(note)
    async with in_transaction():
        if note:
            await UserNote.update_or_create(
                user_id=target, defaults={"note": note, "updated_by": actor}
            )
        else:
            await UserNote.filter(user_id=target).delete()
        await audit(
            actor, "note", target, cleared=note is None
        )  # текст заметки в журнал не пишем


async def set_label(actor: int, target: int, label: str, on: bool) -> None:
    # белый список (trusted) — право старших ролей: он отключает автоматическую заморозку
    await authorize(actor, "trust" if label == "trusted" else "label")
    if label not in LABELS:
        raise AdminError("bad_request")
    async with in_transaction():
        if on:
            await UserLabel.get_or_create(
                user_id=target, label=label, defaults={"by": actor}
            )
            if label == "trusted":
                await _clear_restrictions(target, actor)
        else:
            await UserLabel.filter(user_id=target, label=label).delete()
        await audit(actor, "label", target, label=label, on=on)
    clear_all()


async def _clear_restrictions(target: int, actor: int) -> None:
    """Белый список снимает действующую заморозку и закрывает открытые жалобы."""
    from app.features.security.models import SecurityComplaint

    await UserFreeze.filter(user_id=target, lifted_at=None).update(
        lifted_at=_now(), lifted_by=actor
    )
    await SecurityComplaint.filter(
        user_id=target, status__in=("open", "frozen")
    ).update(status="trusted", resolved_by=actor, resolved_at=_now())


# --- администраторы ----------------------------------------------------------------------


async def appoint(actor: int, target: int, role: str) -> None:
    """Назначает admin или support (меняет роль, если уже назначен). Только root."""
    from app.features.menu.models import BotUser

    await authorize(actor, "admins")
    if role not in ASSIGNABLE:
        raise AdminError("bad_request")
    if target in root_ids():
        raise AdminError("conflict")
    if not await BotUser.filter(user_id=target).exists():
        raise AdminError("not_found")  # назначать можно только того, кто уже писал боту
    async with in_transaction():
        await AdminUser.update_or_create(
            user_id=target, defaults={"role": role, "added_by": actor}
        )
        await audit(actor, "admin_set", target, role=role)
    clear_all()
    await _emit("admin_set", actor, target=target, role=role)


async def dismiss(actor: int, target: int) -> None:
    await authorize(actor, "admins")
    if target == actor or target in root_ids():
        raise AdminError("self" if target == actor else "conflict")
    async with in_transaction():
        if not await AdminUser.filter(user_id=target).delete():
            raise AdminError("not_found")
        await audit(actor, "admin_remove", target)
    clear_all()
    await _emit("admin_remove", actor, target=target)


# --- перерыв, доступ, функции ----------------------------------------------------------------


async def set_maintenance(
    actor: int,
    mode: str | None,
    *,
    text: str | None = None,
    starts_at: int | None = None,
    until: int | None = None,
) -> None:
    """mode=None — выключить. starts_at в будущем — плановый (баннер до начала)."""
    await authorize(actor, "maintenance")
    async with in_transaction():
        if mode is None:
            await flags.drop(flags.MAINTENANCE)
            await audit(actor, "maintenance_off")
        else:
            if mode not in flags.MAINTENANCE_MODES:
                raise AdminError("bad_request")
            now = time.time()
            if (until is not None and until <= now) or (
                starts_at is not None and until is not None and starts_at >= until
            ):
                raise AdminError("bad_request")
            value = {
                "mode": mode,
                "text": clean(text),
                "starts_at": starts_at,
                "until": until,
            }
            await flags.put(flags.MAINTENANCE, value, actor)
            await audit(actor, "maintenance_on", None, **value)
    clear_all()
    await _emit("maintenance", actor, mode=mode, until=until, starts_at=starts_at)


async def set_access(actor: int, mode: str, new_per_day: int | None) -> None:
    await authorize(actor, "access")
    if mode not in flags.ACCESS_MODES or (new_per_day is not None and new_per_day < 0):
        raise AdminError("bad_request")
    async with in_transaction():
        await flags.put(
            flags.ACCESS, {"mode": mode, "new_per_day": new_per_day or None}, actor
        )
        await audit(actor, "access", None, mode=mode, new_per_day=new_per_day)
    clear_all()


async def set_feature(actor: int, name: str, mode: str, reason: str | None) -> None:
    await authorize(actor, "features")
    if name not in flags.FEATURES or mode not in flags.FEATURE_MODES:
        raise AdminError("bad_request")
    reason = clean(reason)
    if mode != "on" and not reason:
        raise AdminError("bad_request")  # выключение без причины не принимаем
    async with in_transaction():
        key = flags.FEATURE_PREFIX + name
        if mode == "on":
            await flags.drop(key)
        else:
            await flags.put(key, {"mode": mode, "reason": reason}, actor)
        await audit(actor, "feature", None, feature=name, mode=mode, reason=reason)
    clear_all()
    _wake_userbot()
    _wake_broadcast()


# --- подключения и счётчики пользователя ---------------------------------------------------------


async def disconnect_userbot(actor: int, target: int) -> bool:
    """Ставит сессию в `removing`: завершает сеанс и стирает строку процесс с блокировкой."""
    from app.features.userbot import queries

    await authorize(actor, "connections")
    if await queries.get_info(target) is None:
        raise AdminError("not_found")
    async with in_transaction():
        await queries.set_status(target, "removing")
        await audit(actor, "userbot_disconnect", target)
    _wake_userbot()
    return True


async def disconnect_mirror(actor: int, target: int) -> bool:
    from app.features.mirror.setup import disconnect_mirror as _disconnect

    await authorize(actor, "connections")
    if not await _disconnect(target):
        raise AdminError("not_found")
    await audit(actor, "mirror_disconnect", target)
    return True


async def reset_alerts(actor: int, target: int) -> int:
    from app.features.alerts.models import Alert

    await authorize(actor, "connections")
    count = await Alert.filter(owner_id=target).delete()
    await audit(actor, "alerts_reset", target, count=count)
    return count


async def reset_counters(actor: int, target: int) -> int:
    from app.features.limits.models import UsageCounter

    await authorize(actor, "connections")
    count = await UsageCounter.filter(owner_id=target).delete()
    await audit(actor, "counters_reset", target, count=count)
    clear_all()
    return count
