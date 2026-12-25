"""Будильник цикла проверок: в простое цикл спит, а не опрашивает БД."""

import asyncio

_event: asyncio.Event | None = None


def event() -> asyncio.Event:
    global _event
    if _event is None:
        _event = asyncio.Event()
    return _event


def reset() -> None:
    global _event
    _event = None


def nudge() -> None:
    if _event is not None:
        _event.set()
