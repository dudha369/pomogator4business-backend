"""Асинхронные фильтры aiogram: роль проверяется по БД (с кэшем), а не по env."""

from aiogram.filters import BaseFilter
from aiogram.types import Message

from app.features.admin.roles import is_admin, is_staff


class IsAdmin(BaseFilter):
    """root или admin (получают оповещения и тариф admin)."""

    async def __call__(self, message: Message) -> bool:
        return bool(message.from_user and await is_admin(message.from_user.id))


class IsStaff(BaseFilter):
    """Любая роль: root, admin, support."""

    async def __call__(self, message: Message) -> bool:
        return bool(message.from_user and await is_staff(message.from_user.id))
