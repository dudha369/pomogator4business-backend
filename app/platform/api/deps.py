"""Общие зависимости FastAPI-эндпоинтов: проверка initData мини-приложения
и поиск бизнес-подключения по владельцу. Используется всеми файлами api/*.
"""

import json
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request

from app.features.admin import activity, gate
from app.features.menu.consent import has_consent
from app.features.weblogin import service as weblogin
from app.platform.api.errors import ApiErrorCode, api_error
from app.platform.tasks import spawn
from app.platform.telegram.auth import validate_init_data
from config import settings
from db.models.connection import get_connection_by_owner

# из браузера закрыты: админка и изменения юзербота (вход в аккаунт Telegram)
_WEB_CLOSED = ("/api/admin",)
_WEB_READ_ONLY = ("/api/userbot",)


async def require_user_any(
    request: Request,
    x_telegram_init_data: str | None = Header(None, alias="X-Telegram-Init-Data"),
    authorization: str | None = Header(None),
):
    """Пользователь из initData или веб-сеанса БЕЗ проверки согласия: только для экрана
    согласия и того, что ему нужно. Остальные эндпоинты — `require_user`."""
    if x_telegram_init_data:
        user = _init_data_user(x_telegram_init_data)
    else:
        user = await _web_user(request, authorization)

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
    if not user.get("web") and activity.due(user["id"]):
        spawn(
            activity.seen(user["id"], user.get("username"), name or None, profile=True),
            name="activity",
        )
    return user


def _init_data_user(init_data: str) -> dict:
    parsed = validate_init_data(init_data, settings.BOT_TOKEN)
    if not parsed:
        raise HTTPException(status_code=401, detail="Invalid init data")
    try:
        return json.loads(parsed["user"])
    except Exception:
        raise HTTPException(
            status_code=401, detail="Missing user in init data"
        ) from None


async def _web_user(request: Request, authorization: str | None) -> dict:
    scheme, _, token = (authorization or "").partition(" ")
    user_id = await weblogin.authenticate(token) if scheme == "Bearer" else None
    if user_id is None:
        raise api_error(401, ApiErrorCode.session_expired)
    if block := await gate.feature_block("web_login", user_id):
        raise gate.block_error(block)
    path = request.url.path
    if path.startswith(_WEB_CLOSED) or (
        path.startswith(_WEB_READ_ONLY) and request.method != "GET"
    ):
        raise api_error(403, ApiErrorCode.not_allowed)
    return {"id": user_id, "web": True}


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
