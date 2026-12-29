"""Вход из браузера через подтверждение в боте. Без aiogram.

В БД только SHA-256 токенов. Ссылка на бота и секрет браузера разные: перехваченная
ссылка сеанс не даёт.
"""

import hashlib
import secrets
import time

from app.features.weblogin.models import WebLogin, WebSession

LOGIN_TTL = 5 * 60
SESSION_TTL = 7 * 24 * 3600
TOUCH_EVERY = 3600  # продлеваем сеанс не чаще раза в час: меньше записей в БД


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def start(user_agent: str) -> tuple[str, str, str]:
    """(токен для ссылки, секрет браузера, проверочный код)."""
    link, poll = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    code = f"{secrets.randbelow(10_000):04}"
    await WebLogin.create(
        link_hash=_hash(link),
        poll_hash=_hash(poll),
        code=code,
        user_agent=user_agent[:200],
        expires_at=int(time.time()) + LOGIN_TTL,
    )
    return link, poll, code


def _pending(link: str):
    return WebLogin.filter(
        link_hash=_hash(link), user_id__isnull=True, expires_at__gt=int(time.time())
    )


async def pending(link: str) -> WebLogin | None:
    """Что показать в боте перед подтверждением: код и устройство."""
    return await _pending(link).first()


async def confirm(link: str, user_id: int) -> bool:
    """Одним UPDATE: второй подтвердивший получает False."""
    return bool(await _pending(link).update(user_id=user_id))


async def exchange(poll: str) -> str | None:
    """Токен сеанса после подтверждения, ровно один раз."""
    now = int(time.time())
    row = await WebLogin.filter(
        poll_hash=_hash(poll), user_id__not_isnull=True, expires_at__gt=now
    ).first()
    # удаление — замок: из двух параллельных опросов сеанс получит один
    if row is None or not await WebLogin.filter(id=row.id).delete():
        return None
    token = secrets.token_urlsafe(32)
    await WebSession.create(
        token_hash=_hash(token),
        user_id=row.user_id,
        user_agent=row.user_agent,
        created_at=now,
        last_used=now,
        expires_at=now + SESSION_TTL,
    )
    return token


async def authenticate(token: str) -> int | None:
    """id пользователя или None. Срок скользящий."""
    now = int(time.time())
    row = await WebSession.filter(token_hash=_hash(token), expires_at__gt=now).first()
    if row is None:
        return None
    if now - row.last_used >= TOUCH_EVERY:
        await WebSession.filter(id=row.id).update(
            last_used=now, expires_at=now + SESSION_TTL
        )
    return row.user_id


async def revoke_all(user_id: int) -> int:
    """«Это не я» / «Завершить все»: сеансы и подтверждённые, но не забранные входы."""
    await WebLogin.filter(user_id=user_id).delete()
    return await WebSession.filter(user_id=user_id).delete()


async def cancel(link: str) -> None:
    await _pending(link).delete()


async def sessions(user_id: int) -> list[WebSession]:
    return await WebSession.filter(
        user_id=user_id, expires_at__gt=int(time.time())
    ).order_by("-last_used")


async def purge(now: int) -> int:
    logins = await WebLogin.filter(expires_at__lte=now).delete()
    return logins + await WebSession.filter(expires_at__lte=now).delete()
