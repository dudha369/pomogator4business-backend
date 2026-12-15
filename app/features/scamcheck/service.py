"""Проверка собеседника: все доступные базы параллельно, общий кэш в памяти процесса.

Находка хранится долго, «не найден» — недолго (аккаунт могут внести позже). Если не ответила
ни одна база, результат не кэшируется. Без БД и aiogram."""

import asyncio
import logging
import time
from dataclasses import dataclass

from app.features.linkscan.verdict import SUSPICIOUS, Verdict, merge_all
from app.features.scamcheck import providers
from config import settings

logger = logging.getLogger("bot.scamcheck")

_MAX_CACHE = 2000


@dataclass(frozen=True)
class Result:
    verdict: Verdict
    answered: tuple[
        str, ...
    ] = ()  # какие базы ответили (в уведомлении не показываются)

    @property
    def checked(self) -> bool:
        return bool(self.answered)


_CACHE: dict[int, tuple[float, Result]] = {}


def clear_cache() -> None:
    _CACHE.clear()


async def _ask(source: providers.Source, user_id: int) -> Verdict | None:
    try:
        return await asyncio.wait_for(source.check(user_id), settings.SCAMCHECK_TIMEOUT)
    except Exception as error:  # в т.ч. TimeoutError; текст ошибки в лог не пишем
        source.note(False)
        logger.warning("%s: нет ответа (%s)", source.name, type(error).__name__)
        return None


async def check(user_id: int) -> Result:
    hit = _CACHE.get(user_id)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    sources = [s for s in providers.SOURCES if s.available()]
    answers = await asyncio.gather(*(_ask(s, user_id) for s in sources))
    got = [(s.name, v) for s, v in zip(sources, answers, strict=True) if v is not None]
    result = Result(merge_all(v for _, v in got), tuple(name for name, _ in got))
    if result.checked:
        minutes = (
            settings.SCAMCHECK_HIT_TTL_MINUTES
            if result.verdict.level >= SUSPICIOUS
            else settings.SCAMCHECK_CLEAN_TTL_MINUTES
        )
        if len(_CACHE) >= _MAX_CACHE:
            _CACHE.clear()
        _CACHE[user_id] = (time.monotonic() + minutes * 60, result)
    return result
