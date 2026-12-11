"""Общие зависимости FastAPI-эндпоинтов: проверка initData мини-приложения
и поиск бизнес-подключения по владельцу. Используется всеми файлами api/*.
"""

import json
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from app.features.admin import activity, gate
from app.features.menu.consent import has_consent
from app.platform.api.errors import ApiErrorCode, api_error
from app.platform.tasks import spawn
from app.platform.telegram.auth import validate_init_data
from config import settings
from db.models.connection import get_connection_by_owner


async def require_user_any(
    x_telegram_init_data: str = Header(..., alias="X-Telegram-Init-Data"),
):
    """Пользователь из initData БЕЗ проверки согласия: только для экрана согласия и того,
    что ему нужно (язык, стикеры, эмодзи). Остальные эндпоинты — `require_user`."""
    parsed = validate_init_data(x_telegram_init_data, settings.BOT_TOKEN)
    if not parsed:
        raise HTTPException(status_code=401, detail="Invalid init data")

    try:
        user = json.loads(parsed["user"])
    except Exception:
        raise HTTPException(
            status_code=401, detail="Missing user in init data"
        ) from None

    # бан, перерыв, закрытый доступ (персонал проходит всегда); коды и поля — для фронтенда
    if block := await gate.user_block(user["id"]):
        raise gate.block_error(block)
    await _rate_limit(user["id"])
    allowed = {
        int(part)
        for part in settings.ALLOWED_USER_IDS.split(",")
        if part.strip().isdigit()
    }
    if allowed and user.get("id") not in allowed:
        raise HTTPException(status_code=403, detail={"reason": "access_denied"})

    # last_seen и user_daily: фоном и не чаще раза в N минут на человека
    name = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p)
    if activity.due(user["id"]):
        spawn(
            activity.seen(user["id"], user.get("username"), name or None, profile=True),
            name="activity",
        )
    return user


async def require_user(user: dict = Depends(require_user_any)):
    """Пользователь, принявший условия текущей версии (иначе 403 `terms_required`:
    фронтенд показывает экран согласия с кнопкой «Принимаю»)."""
    if not await has_consent(user["id"]):
        raise api_error(403, ApiErrorCode.terms_required)
    return user


async def _rate_limit(user_id: int) -> None:
    """Общий ограничитель запросов мини-приложения на человека. Персонал не ограничивается."""
    from app.features.admin.roles import is_staff
    from app.features.security import limiter, signals

    retry = limiter.hit("api", user_id, settings.SECURITY_API_PER_MINUTE)
    if retry is None or await is_staff(user_id):
        return
    signals.record(user_id, "rate_limited")
    raise api_error(429, ApiErrorCode.rate_limited, retry_after=retry)


async def require_connection(owner_id: int):
    connection = await get_connection_by_owner(owner_id)
    if not connection:
        raise HTTPException(status_code=404, detail="Business connection not found")
    return connection


@dataclass
class Owner:
    """Владелец, открывший мини-приложение, и его бизнес-подключение."""

    user: dict  # данные пользователя из initData (id, имя, язык...)
    connection: dict

    @property
    def id(self) -> int:
        return self.user["id"]


async def current_owner(user: dict = Depends(require_user)) -> Owner:
    """Зависимость для эндпоинтов, которым нужно и подтверждённый пользователь,
    и его бизнес-подключение: один вызов вместо пары require_user +
    require_connection. Нет подключения — 404, как и раньше."""
    return Owner(user=user, connection=await require_connection(user["id"]))
