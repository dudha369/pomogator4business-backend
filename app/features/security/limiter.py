"""Общий ограничитель частоты на человека (скользящее окно, в памяти процесса).

Память, а не БД: ограничитель срабатывает на всплеск за секунды, писать в Neon на каждое
сообщение дорого, а во время деплоя (два процесса на минуту) лимит просто вдвое мягче.
Решения о доступе (заморозка, бан) от него НЕ зависят и живут в БД."""

import math
import time
from collections import deque

_hits: dict[tuple[str, int], deque[float]] = {}
_MAX_KEYS = 50_000  # страховка памяти


def hit(scope: str, user_id: int, limit: int, window: float = 60.0) -> int | None:
    """Засчитывает действие. None — можно; иначе число секунд до освобождения окна.
    Отклонённые попытки окно не продлевают."""
    if limit <= 0:
        return None
    now = time.monotonic()
    key = (scope, user_id)
    queue = _hits.get(key)
    if queue is None:
        if len(_hits) >= _MAX_KEYS:
            purge()
        queue = _hits[key] = deque()
    while queue and now - queue[0] > window:
        queue.popleft()
    if len(queue) >= limit:
        return max(1, math.ceil(window - (now - queue[0])))
    queue.append(now)
    return None


def purge(window: float = 60.0) -> None:
    """Убирает ключи без свежих действий (зовёт цикл записи сигналов)."""
    now = time.monotonic()
    for key in [k for k, q in _hits.items() if not q or now - q[-1] > window]:
        del _hits[key]


def reset() -> None:
    _hits.clear()
