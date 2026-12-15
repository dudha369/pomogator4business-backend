"""Каталог команд для меню «Функционал»: группы, карточка модуля, включение. Без aiogram.

Группа задаётся здесь (в реестре команд групп нет). Модуль без группы не теряется — попадает
в «other», а тест требует назначить ему группу. Доступность по тарифу и переопределения
администратора берутся из `limits.modules`."""

import html
import re
from dataclasses import dataclass

from app.features.limits import modules as access
from app.features.limits.modules import Access
from app.platform.i18n import LOCALES, t
from app.platform.telegram.registry import registry
from db.models.command_alias import list_command_aliases
from db.models.connection import get_connection_by_owner
from db.models.module_settings import (
    disable_module,
    enable_module,
    list_disabled_modules,
)

OTHER = "other"
GROUPS: dict[str, tuple[str, ...]] = {
    "games": (
        "ttt",
        "chk",
        "ms",
        "g2048",
        "quiz",
        "rps",
        "hangman",
        "wordle",
        "city",
        "guess",
        "dice",
        "eightball",
        "flip",
    ),
    "fun": (
        "dem",
        "quote",
        "text",
        "wanted",
        "fake",
        "ascii",
        "pet",
        "compliment",
        "roast",
        "joke",
        "haha",
        "plove",
        "split",
        "type",
        "typing",
    ),
    "tools": (
        "calc",
        "qr",
        "tr",
        "sw",
        "timer",
        "bomb",
        "poll",
        "stt",
        "story",
        "templates",
        "readall",
        "reminders",
        "ping",
    ),
    "chat": ("autoreply", "echo", "mute", "panic", "spam", "voice", "profile"),
    "protect": ("archive", "scam", "check"),
}
GROUP_ORDER = (*GROUPS, OTHER)

# права, без которых часть модулей работает не полностью (красной кнопки не вызывают)
MODULE_RIGHTS = {
    "profile": ("can_edit_name", "can_edit_bio", "can_edit_profile_photo"),
    "story": ("can_manage_stories",),
}

SCOPE_BOTH = "both"


def group_of(module: str) -> str:
    return next((g for g, mods in GROUPS.items() if module in mods), OTHER)


def groups() -> dict[str, list[str]]:
    """Группа → модули реестра (по порядку из GROUPS, незнакомые — по алфавиту в конце)."""
    present = set(registry.modules())
    result: dict[str, list[str]] = {
        g: [m for m in mods if m in present] for g, mods in GROUPS.items()
    }
    result[OTHER] = sorted(m for m in present if group_of(m) == OTHER)
    return {g: mods for g, mods in result.items() if mods}


def title(module: str, locale: str) -> str:
    """Название модуля: своё (`menu.mod.<модуль>`), иначе название первой команды."""
    key = f"menu.mod.{module}"
    if key in LOCALES.get(locale, LOCALES["ru"]) or key in LOCALES["ru"]:
        return t(key, locale)
    commands = registry.modules().get(module) or []
    return t(f"cmdmeta.{commands[0].name}.title", locale) if commands else module


def with_prefix(text: str, prefix: str) -> str:
    """Подставляет префикс владельца вместо точки в начале команды (`.ttt` → `!ttt`)."""
    return re.sub(r"(^|(?<=\s))\.(?=\w)", lambda _: prefix, text)


@dataclass(frozen=True)
class Row:
    module: str
    enabled: bool  # включён самим владельцем
    access: Access


async def _disabled(owner_id: int) -> tuple[bool, set[str]]:
    connection = await get_connection_by_owner(owner_id)
    if not connection:
        return False, set()
    return True, await list_disabled_modules(connection["connection_id"])


async def overview(owner_id: int) -> dict[str, list[Row]]:
    """Группы со строками модулей; скрытые администратором не попадают."""
    _, disabled = await _disabled(owner_id)
    hidden = {m for m, o in (await access.overrides()).items() if o.hidden}
    result: dict[str, list[Row]] = {}
    for group, mods in groups().items():
        rows = [
            Row(m, m not in disabled, await access.peek(owner_id, m))
            for m in mods
            if m not in hidden
        ]
        if rows:
            result[group] = rows
    return result


def mark(row: Row) -> str:
    """Имя эмодзи состояния модуля в списке."""
    if row.access.state is access.State.off:
        return "stop"  # выключил администратор
    if row.access.state is access.State.locked:
        return "lock"
    return "ok" if row.enabled else "cancel"


@dataclass(frozen=True)
class Card:
    module: str
    title: str
    description: str
    commands: list[dict]  # usage, short, both
    aliases: list[str]
    enabled: bool
    has_connection: bool
    access: Access
    missing_rights: tuple[str, ...]


async def card(owner_id: int, module: str, locale: str) -> Card | None:
    commands = registry.modules().get(module)
    if commands is None:
        return None
    override = (await access.overrides()).get(module)
    if override and override.hidden:
        return None
    connection = await get_connection_by_owner(owner_id)
    prefix = connection["prefix"] if connection else "."
    has_connection = bool(connection)
    disabled = (
        await list_disabled_modules(connection["connection_id"])
        if connection
        else set()
    )
    names = {c.name for c in commands}
    custom = [
        a["alias"]
        for a in await list_command_aliases(owner_id)
        if a["command"] in names
    ]
    aliases = [prefix + a for c in commands for a in c.aliases] + [
        prefix + a for a in custom
    ]
    own = override.description.get(locale) if override else None
    long_key = f"cmdmeta.{commands[0].name}.long" if len(commands) == 1 else None
    description = own or (t(long_key, locale) if long_key else "")
    if description == long_key:  # у команды нет длинного описания
        description = ""
    rights_json = (connection or {}).get("rights_json")
    from app.features.menu.service import missing_optional

    needed = set(MODULE_RIGHTS.get(module, ()))
    missing = tuple(r for r in missing_optional(rights_json) if r in needed)
    return Card(
        module=module,
        title=title(module, locale),
        description=description,
        commands=[
            {
                "usage": with_prefix(t(f"cmdmeta.{c.name}.usage", locale), prefix),
                "short": t(f"cmdmeta.{c.name}.short", locale),
                "both": c.scope == SCOPE_BOTH,
            }
            for c in commands
        ],
        aliases=aliases,
        enabled=module not in disabled,
        has_connection=has_connection,
        access=await access.peek(owner_id, module),
        missing_rights=missing,
    )


async def toggle(owner_id: int, module: str) -> bool | None:
    """Переключает модуль; новое состояние (True — включён) или None, если нельзя:
    нет подключения, нет такого модуля или модуль закрыт тарифом/администратором."""
    if module not in registry.modules():
        return None
    connection = await get_connection_by_owner(owner_id)
    if not connection:
        return None
    state = (await access.peek(owner_id, module)).state
    if state in (access.State.locked, access.State.off):
        return None
    connection_id = connection["connection_id"]
    if module in await list_disabled_modules(connection_id):
        await enable_module(connection_id, module)
        return True
    await disable_module(connection_id, module)
    return False


def esc(text: str) -> str:
    return html.escape(text, quote=False)
