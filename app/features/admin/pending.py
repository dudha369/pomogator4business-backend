"""Одноразовые токены подтверждения опасных действий в боте («вторым нажатием»).

Данные действия лежат на сервере, в `callback_data` — только токен (там 64 байта). Токен
привязан к администратору, живёт 5 минут и сгорает при первом использовании."""

import secrets
import time

TTL = 300
_store: dict[str, tuple[int, float, dict]] = {}


def put(actor: int, action: str, **payload) -> str:
    now = time.monotonic()
    for key in [k for k, (_, exp, _) in _store.items() if exp < now]:
        del _store[key]
    token = secrets.token_urlsafe(6)
    _store[token] = (actor, now + TTL, {"action": action, **payload})
    return token


def take(actor: int, token: str) -> dict | None:
    """Забирает действие (повторно не отдаст). Чужой или устаревший токен — None."""
    entry = _store.get(token)
    if entry is None or entry[0] != actor:
        return None
    del _store[token]
    return entry[2] if entry[1] >= time.monotonic() else None
