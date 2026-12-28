"""Алиасы с учётом настроек владельца: поиск команды, добавление, отключение. Без aiogram.

Порядок поиска: основное имя команды → алиас владельца → встроенный алиас.
Отключённый встроенный алиас — строка в `command_aliases` с пустой командой."""

import re
from dataclasses import dataclass

from app.platform.telegram.registry import Command, fold, registry
from db.models.command_alias import (
    count_command_aliases,
    delete_command_alias,
    get_command_alias,
    list_command_aliases,
    set_command_alias,
)

MAX_ALIASES_PER_OWNER = 30
DISABLED = ""
_ALIAS_RE = re.compile(r"^\S{1,32}$")


@dataclass(frozen=True)
class Alias:
    text: str
    on: bool = True


def normalize(raw: str, prefix: str = "") -> str:
    alias = raw.strip().lower()
    # пользователь мог ввести алиас вместе с префиксом (".п") — это не часть имени
    if prefix and alias.startswith(prefix):
        alias = alias[len(prefix) :]
    return fold(alias)


async def _row(owner_id: int, alias: str) -> tuple[str, str | None]:
    """(как записан в БД, команда). Старые записи могли сохраниться с «ё»."""
    for key in dict.fromkeys((fold(alias), alias.lower())):
        target = await get_command_alias(owner_id, key)
        if target is not None:
            return key, target
    return fold(alias), None


async def resolve(owner_id: int | None, alias: str) -> Command | None:
    cmd = registry.by_name(alias)
    if cmd:
        return cmd
    if owner_id is not None:
        _, target = await _row(owner_id, alias)
        if target is not None:
            return registry.by_name(target) if target else None
    return registry.find(alias)


async def of_command(owner_id: int, name: str) -> list[Alias]:
    """Встроенные (включая отключённые), затем свои. Перенесённые на другую команду
    встроенные здесь не показываются."""
    cmd = registry.by_name(name)
    if cmd is None:
        return []
    own = {r["alias"]: r["command"] for r in await list_command_aliases(owner_id)}
    result, builtin = [], set()
    for alias in cmd.aliases:
        key = fold(alias)
        builtin.add(key)
        target = own.get(key, cmd.name)
        if target in (cmd.name, DISABLED):
            result.append(Alias(alias, target != DISABLED))
    result += [
        Alias(alias)
        for alias, target in own.items()
        if target == cmd.name and fold(alias) not in builtin
    ]
    return result


async def add(owner_id: int, name: str, raw: str, prefix: str = "") -> str | None:
    """Добавляет, переносит или возвращает алиас. Ошибка: invalid | taken | limit."""
    alias = normalize(raw, prefix)
    if not _ALIAS_RE.match(alias):
        return "invalid"
    if registry.by_name(alias):
        return "taken"
    stored, target = await _row(owner_id, alias)
    if registry.find(alias) is registry.by_name(name):
        if target is None:
            return "taken"  # уже работает
        await delete_command_alias(owner_id, stored)  # возврат к стандартному
        return None
    if target:
        return "taken"
    if await count_command_aliases(owner_id) >= MAX_ALIASES_PER_OWNER:
        return "limit"
    await set_command_alias(owner_id, stored, name)
    return None


async def remove(owner_id: int, raw: str) -> bool:
    """Свой алиас удаляется (перенесённый встроенный возвращается на место),
    нетронутый встроенный — отключается."""
    alias = raw.strip().lower()
    stored, target = await _row(owner_id, alias)
    if target:
        return await delete_command_alias(owner_id, stored)
    if target is None and registry.find(alias) and not registry.by_name(alias):
        await set_command_alias(owner_id, stored, DISABLED)
        return True
    return False
