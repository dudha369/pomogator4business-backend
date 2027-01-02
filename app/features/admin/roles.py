"""Роли администраторов. Без aiogram.

root — только `ADMIN_USER_IDS` (неснимаемые), admin и support — таблица `admin_users`.
Права — таблица `PERMS` в коде, а не в БД: меняются деплоем."""

from app.features.admin.models import AdminUser
from app.features.limits.plans import admin_ids as _root_ids
from app.platform.ttl_cache import cached, ttl_cache

ROOT, ADMIN, SUPPORT = "root", "admin", "support"
ASSIGNABLE = (ADMIN, SUPPORT)

_ALL = frozenset({ROOT, ADMIN, SUPPORT})
_SENIOR = frozenset({ROOT, ADMIN})
PERMS: dict[str, frozenset[str]] = {
    "view": _ALL,
    "warn": _ALL,
    "note": _ALL,
    "label": _ALL,
    "ban": _ALL,
    "unban": _ALL,
    "freeze": _ALL,  # заморозка и снятие, закрытие жалобы (задача 36)
    "unfreeze": _ALL,
    "trust": _SENIOR,  # белый список (метка trusted): не замораживается автоматикой
    "amnesty": _SENIOR,
    "connections": _SENIOR,  # отключить юзербота и зеркало, сбросить alerts и счётчики
    "maintenance": _SENIOR,
    "access": _SENIOR,
    "features": _SENIOR,
    "admins": frozenset({ROOT}),
    "plans_edit": _SENIOR,  # матрица тарифов, лимиты, план пользователя (задача 30)
    "refund": _SENIOR,  # возврат Stars и ручное начисление
    "promo": _SENIOR,  # промокоды и награды рефералов
    "commands_edit": _SENIOR,  # скрыть/выключить модуль, описания
    "broadcast": _SENIOR,  # рассылки и объявления (задача 31); support только смотрит
    "test": _SENIOR,  # режим тестирования над собой (задача 37); у support нет админского тарифа
}


def root_ids() -> frozenset[int]:
    return _root_ids()


@cached("admin_users")
async def _stored_role(user_id: int) -> str | None:
    row = await AdminUser.filter(user_id=user_id).values_list("role", flat=True)
    return row[0] if row else None


async def role_of(user_id: int, *, fresh: bool = False) -> str | None:
    """root | admin | support | None. `fresh` — без кэша (опасные действия)."""
    if user_id in root_ids():
        return ROOT
    if fresh:
        return await _stored_role.__wrapped__(user_id)
    return await _stored_role(user_id)


def can(role: str | None, perm: str) -> bool:
    return role in PERMS[perm]


async def is_staff(user_id: int) -> bool:
    """Любая роль: проходит перерыв, закрытый доступ и kill-switch."""
    return await role_of(user_id) is not None


async def is_admin(user_id: int) -> bool:
    """root или admin: получает тариф `admin` без лимитов."""
    return await role_of(user_id) in _SENIOR


@ttl_cache
async def _stored_ids() -> frozenset[int]:
    return frozenset(
        await AdminUser.filter(role=ADMIN).values_list("user_id", flat=True)
    )


async def admin_ids() -> frozenset[int]:
    """Получатели операционных оповещений: root и admin."""
    return root_ids() | await _stored_ids()
