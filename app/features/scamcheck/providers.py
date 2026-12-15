"""Базы нежелательных аккаунтов за общим интерфейсом `Source.check(user_id)`.

Во внешние базы уходит только числовой id. `check` возвращает `Verdict` (в т.ч. чистый:
«проверили, записи нет») или None — «ответа нет» (выключена, пауза, лимит, сбой).
Серия сбоев ставит базу на паузу, чтобы не ждать таймаут на каждом новом контакте.
В логах только имя базы и тип ошибки.
"""

import logging
import time

from app.features.linkscan.providers import http_json
from app.features.linkscan.ratelimit import TokenBucket
from app.features.linkscan.verdict import CLEAN, DANGER, SUSPICIOUS, Verdict
from config import settings

logger = logging.getLogger("bot.scamcheck")

FAIL_LIMIT = 3  # подряд без ответа → пауза
PAUSE_SECONDS = 300


def _truthy(value) -> bool:
    return value is True or value in (1, "1", "true", "True")


class Source:
    name = ""

    def __init__(self, per_minute: int) -> None:
        self.bucket = TokenBucket(max(per_minute, 1))
        self._fails = 0
        self._paused_until = 0.0

    def enabled(self) -> bool:
        return False

    def available(self) -> bool:
        return self.enabled() and time.monotonic() >= self._paused_until

    def note(self, answered: bool) -> None:
        if answered:
            self._fails = 0
            return
        self._fails += 1
        if self._fails >= FAIL_LIMIT:
            self._fails = 0
            self._paused_until = time.monotonic() + PAUSE_SECONDS
            logger.warning("%s: серия сбоев, пауза %s с", self.name, PAUSE_SECONDS)

    async def lookup(self, user_id: int) -> Verdict | None:
        raise NotImplementedError

    async def check(self, user_id: int) -> Verdict | None:
        if not self.available() or not self.bucket.try_acquire():
            return None
        verdict = await self.lookup(user_id)
        self.note(verdict is not None)
        return verdict


class CAS(Source):
    """Combot Anti-Spam: бесплатный API без ключа. База СПАМЕРОВ, не только мошенников."""

    name = "cas"
    URL = "https://api.cas.chat/check?user_id={}"

    def __init__(self) -> None:
        super().__init__(settings.SCAMCHECK_CAS_PER_MIN)

    def enabled(self) -> bool:
        return settings.SCAMCHECK_CAS

    async def lookup(self, user_id: int) -> Verdict | None:
        status, body = await http_json("GET", self.URL.format(int(user_id)))
        if status != 200 or not isinstance(body, dict):
            return None
        if body.get("ok") is True:
            return Verdict(DANGER, ("cas_ban",), ("cas",))
        if (
            body.get("ok") is False
            and "not found" in str(body.get("description", "")).lower()
        ):
            return Verdict()  # записи нет
        return None


class Lols(Source):
    """lols.bot: бесплатный API без ключа; поля разбираем осторожно (формат не гарантирован)."""

    name = "lols"
    URL = "https://api.lols.bot/account?id={}"

    def __init__(self) -> None:
        super().__init__(settings.SCAMCHECK_LOLS_PER_MIN)

    def enabled(self) -> bool:
        return settings.SCAMCHECK_LOLS

    async def lookup(self, user_id: int) -> Verdict | None:
        status, body = await http_json("GET", self.URL.format(int(user_id)))
        if status != 200 or not isinstance(body, dict):
            return None
        if "banned" not in body and body.get("ok") is not True:
            return None  # формат не узнали — это «нет ответа», а не «чисто»
        reasons: list[str] = []
        if _truthy(body.get("banned")):
            reasons.append("lols_ban")
        if _truthy(body.get("scammer")):
            reasons.append("lols_scammer")
        if reasons:
            return Verdict(DANGER, tuple(reasons), ("lols",))
        limit = settings.SCAMCHECK_LOLS_SPAM_FACTOR
        try:
            factor = float(body.get("spam_factor") or 0)
        except (TypeError, ValueError):
            factor = 0.0
        if limit > 0 and factor >= limit:
            return Verdict(SUSPICIOUS, ("lols_spam",), ("lols",))
        return Verdict(CLEAN)


SOURCES: tuple[Source, ...] = (CAS(), Lols())
