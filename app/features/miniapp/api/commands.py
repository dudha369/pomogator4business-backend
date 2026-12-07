"""GET /commands — список всех команд бота для отображения в мини-приложении."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.features.limits import modules
from app.platform.i18n import t
from app.platform.telegram.registry import registry

router = APIRouter()


class CommandInfo(BaseModel):
    module: str
    name: str
    aliases: list[str]
    title: str
    description: str
    badge: str | None = None
    long_description: str
    usage: str
    owner_only: bool
    scope: str


class CommandsOut(BaseModel):
    commands: list[CommandInfo]


@router.get("/commands", response_model=CommandsOut)
async def list_commands(locale: str = "ru"):
    result = []
    over = await modules.overrides()
    for module_name, commands in sorted(registry.modules().items()):
        if module_name in over and over[module_name].hidden:
            continue  # скрыто администратором (задача 30)
        for cmd in commands:
            result.append(
                {
                    "module": module_name,
                    "name": cmd.name,
                    "aliases": cmd.aliases,
                    "title": t(f"cmdmeta.{cmd.name}.title", locale),
                    "description": t(f"cmdmeta.{cmd.name}.short", locale),
                    "badge": over[module_name].badge if module_name in over else None,
                    "long_description": t(f"cmdmeta.{cmd.name}.long", locale),
                    "usage": t(f"cmdmeta.{cmd.name}.usage", locale),
                    "owner_only": cmd.owner_only,
                    "scope": cmd.scope,
                }
            )
    return {"commands": result}
