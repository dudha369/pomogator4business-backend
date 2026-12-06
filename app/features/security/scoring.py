"""Оценка риска: чистые функции без БД и aiogram.

Оценка = сумма весов событий с затуханием: вес события вдвое меньше через
`SECURITY_HALF_LIFE_HOURS`. Веса, пороги и период — в коде и env, не в БД (меняются деплоем).
Вид сигнала — только метаданные: что произошло и сколько раз, без содержимого."""

from collections import Counter
from collections.abc import Iterable

from config import settings

# вес ОДНОГО срабатывания; за один сброс буфера считается не больше CAP срабатываний
WEIGHTS: dict[str, float] = {
    "rate_limited": 1.0,  # упёрся в общий ограничитель (личка бота или API)
    "cmd_burst": 1.0,  # серия команд владельца в бизнес-чатах сверх нормы
    "mirror_attempt": 3.0,  # попытка подключить токен зеркала
    "userbot_login": 3.0,  # запуск входа юзербота
    "archive_export": 2.0,  # экспорт архива
    "rules_change": 0.25,  # включение/выключение чата архива
    "referral_self": 5.0,  # приглашение самого себя по своей ссылке
    "referral_burst": 8.0,  # много новых по одной реферальной ссылке за час
    "promo_fail": 2.0,  # неверный промокод (перебор)
}
CAP = 20


def weights() -> dict[str, float]:
    """Веса из кода с переопределением `SECURITY_WEIGHTS="вид=вес,…"` (мусор пропускается)."""
    result = dict(WEIGHTS)
    for part in settings.SECURITY_WEIGHTS.split(","):
        kind, _, value = part.partition("=")
        try:
            if kind.strip() in result:
                result[kind.strip()] = max(0.0, float(value))
        except ValueError:
            continue
    return result


def row_weight(kind: str, count: int) -> float:
    """Вес строки события: вес срабатывания × число повторов (с потолком)."""
    return weights().get(kind, 0.0) * min(max(count, 1), CAP)


def decayed(weight: float, age_seconds: float) -> float:
    return weight * 0.5 ** (
        max(age_seconds, 0.0) / (settings.SECURITY_HALF_LIFE_HOURS * 3600)
    )


def score(events: Iterable[tuple[float, float]], now: float) -> float:
    """events — пары (вес, unix-время события)."""
    return sum(decayed(weight, now - ts) for weight, ts in events)


def summary(events: Iterable[tuple[str, float, int]]) -> list[dict]:
    """Объяснение оценки: [{kind, count, weight}] по убыванию веса. events — (вид, вес, число)."""
    counts: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    for kind, weight, count in events:
        counts[kind] += count
        totals[kind] += weight
    return [
        {"kind": kind, "count": counts[kind], "weight": round(totals[kind], 2)}
        for kind, _ in totals.most_common()
    ]
