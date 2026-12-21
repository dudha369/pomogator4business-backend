"""Последнее служебное сообщение о подключении (инструкция или уведомление): следующее
уведомление заменяет его, чтобы чат не засорялся. Только в памяти процесса: после
перезапуска старое сообщение просто остаётся."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Mark:
    bot_id: int | None
    kind: str  # guide | ok | rights | pending | off
    message_id: int


_marks: dict[int, Mark] = {}


def remember(owner_id: int, bot_id: int | None, kind: str, message_id: int) -> None:
    _marks[owner_id] = Mark(bot_id, kind, message_id)


def get(owner_id: int) -> Mark | None:
    return _marks.get(owner_id)


def forget(owner_id: int, message_id: int) -> None:
    """Сообщение занял другой экран меню: удалять его больше нельзя."""
    mark = _marks.get(owner_id)
    if mark and mark.message_id == message_id:
        del _marks[owner_id]


def clear() -> None:
    _marks.clear()
