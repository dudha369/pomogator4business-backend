"""Экраны алиасов: `al:<модуль>` (выбор команды), `alc:<команда>` (её алиасы),
`aa:<команда>` (ввод нового)."""

from zlib import crc32

from app.features.menu import catalog
from app.features.menu import keyboards as k
from app.features.menu.catalog import esc
from app.features.menu.screens import Ctx, Screen
from app.platform.i18n import t
from app.platform.telegram import aliases
from app.platform.telegram.buttons import button, zigzag
from app.platform.telegram.registry import registry
from db.models.connection import get_connection_by_owner


async def prefix_of(owner_id: int) -> str:
    connection = await get_connection_by_owner(owner_id)
    return connection["prefix"] if connection else "."


def _key(alias: str) -> str:
    """Короткий ключ для callback_data: кириллица не помещается в 64 байта."""
    return f"{crc32(alias.encode()):08x}"


def _back_from(ctx: Ctx, name: str) -> list:
    module = registry.by_name(name).module
    single = len(registry.modules()[module]) == 1
    return k.back(ctx.locale, f"m:{'fm' if single else 'al'}:{module}")


async def commands(ctx: Ctx, module: str) -> Screen:
    found = registry.modules().get(module)
    if not found:
        from app.features.menu import screens_commands

        return await screens_commands.groups(ctx)
    if len(found) == 1:
        return await command(ctx, found[0].name)
    prefix = await prefix_of(ctx.owner_id)
    buttons = [
        button(f"{prefix}{c.name}", "prefix", callback_data=f"m:alc:{c.name}")
        for c in found
    ]
    text = t("menu.al.choose", ctx.locale, title=esc(catalog.title(module, ctx.locale)))
    return text, k.kb(*zigzag(buttons), k.back(ctx.locale, f"m:fm:{module}"))


async def command(ctx: Ctx, name: str) -> Screen:
    if registry.by_name(name) is None:
        from app.features.menu import screens_commands

        return await screens_commands.groups(ctx)
    loc, prefix = ctx.locale, await prefix_of(ctx.owner_id)
    items = await aliases.of_command(ctx.owner_id, name)
    buttons = [
        button(
            f"{prefix}{a.text}",
            "trash" if a.on else "refresh",
            callback_data=f"m:ax:{name}:{_key(a.text)}",
        )
        for a in items
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([k.btn(loc, "menu.al.btn.add", f"m:aa:{name}", "add", "success")])
    text = t(
        "menu.al.list",
        loc,
        command=esc(prefix + name),
        count=sum(a.on for a in items),
    )
    return text, k.kb(*rows, _back_from(ctx, name))


async def prompt(ctx: Ctx, name: str) -> Screen:
    if registry.by_name(name) is None:
        return await command(ctx, name)
    command_text = esc(await prefix_of(ctx.owner_id) + name)
    text = t("menu.al.prompt", ctx.locale, command=command_text)
    return text, k.kb(k.back(ctx.locale, f"m:alc:{name}"))


async def toggle(owner_id: int, name: str, key: str) -> str:
    """Отключает, удаляет или возвращает алиас с кнопки; ключ всплывающей подсказки."""
    for item in await aliases.of_command(owner_id, name):
        if _key(item.text) != key:
            continue
        if item.on:
            done = await aliases.remove(owner_id, item.text)
            return "menu.al.toast.off" if done else "menu.al.toast.stale"
        error = await aliases.add(owner_id, name, item.text)
        return f"menu.al.error.{error}" if error else "menu.al.toast.on"
    return "menu.al.toast.stale"


async def render(screen: str, ctx: Ctx) -> Screen:
    kind, _, arg = screen.partition(":")
    handler = {"al": commands, "alc": command, "aa": prompt}[kind]
    return await handler(ctx, arg)
