from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.platform.telegram.default_aliases import DEFAULT_ALIASES

if TYPE_CHECKING:
    from app.platform.telegram.context import CommandContext


def fold(alias: str) -> str:
    """Регистр и «ё» в алиасах не различаются."""
    return alias.lower().replace("ё", "е")


@dataclass
class Command:
    name: str
    handler: Callable[["CommandContext"], Awaitable[None]]
    module: str
    aliases: list = field(default_factory=list)
    owner_only: bool = True
    # где команда работает: "chat" — в бизнес-чатах (по умолчанию),
    # "bot" — только в личке с ботом, "both" — и там и там
    scope: str = "chat"


class CommandRegistry:
    def __init__(self):
        self._by_alias = {}
        self._by_name = {}
        self._modules = {}
        # (module, handler): кто получает неизвестный алиас (сейчас — угадывание wordle)
        self._fallbacks = []

    def add_fallback(self, module: str, handler):
        """handler(bot, connection, message, locale, alias) вызывается для алиаса без команды."""
        self._fallbacks.append((module, handler))

    def fallbacks(self):
        return tuple(self._fallbacks)

    def register(self, cmd: Command):
        cmd.aliases = [*cmd.aliases, *DEFAULT_ALIASES.get(cmd.name, ())]
        self._by_name[cmd.name] = cmd
        self._by_alias[cmd.name] = cmd
        for alias in cmd.aliases:
            self._by_alias[fold(alias)] = cmd
        self._modules.setdefault(cmd.module, []).append(cmd)

    def find(self, alias: str):
        """Команда по имени или встроенному алиасу (без настроек владельца)."""
        return self._by_alias.get(fold(alias))

    def by_name(self, name: str):
        return self._by_name.get(fold(name))

    def modules(self):
        return self._modules

    def register_passive_module(self, name):
        self._modules.setdefault(name, [])


registry = CommandRegistry()


def command(name, aliases=None, module=None, owner_only=True, scope="chat"):
    def decorator(func):
        registry.register(
            Command(
                name=name,
                handler=func,
                module=module or name,
                aliases=aliases or [],
                owner_only=owner_only,
                scope=scope,
            )
        )
        return func

    return decorator
