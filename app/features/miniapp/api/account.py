"""Сводка для вкладки "Аккаунт" мини-приложения: подключение, зеркало,
эмодзи-статус, часовой пояс, рекламные рассылки."""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.features.emoji_clock.api import build_styles_payload
from app.features.emoji_clock.queries import (
    get_emoji_status_style,
    is_emoji_status_enabled,
    is_emoji_status_granted,
)
from app.features.menu import service as menu_service
from app.features.mirror.queries import get_mirror
from app.platform.api.deps import require_user
from app.platform.api.schemas import EmojiStatusState, MirrorStatus
from db.models.connection import get_connection_by_owner
from db.models.user_locale import (
    get_timezone_name,
    get_timezone_offset,
    is_valid_timezone,
    set_timezone_name,
    set_timezone_offset,
)

router = APIRouter()


class ConnectionInfo(BaseModel):
    owner_name: str | None
    owner_username: str | None
    prefix: str
    rights: dict[str, bool | None]  # права бизнес-бота (BusinessBotRights)


class AccountOut(BaseModel):
    connection: ConnectionInfo | None
    mirror: MirrorStatus
    emoji_status: EmojiStatusState
    timezone_offset_minutes: int
    timezone: str | None
    promo_opt_out: (
        bool  # отказался от рекламных рассылок (служебные приходят всё равно)
    )


class TimezoneOut(BaseModel):
    offset_minutes: int
    timezone: str | None


@router.get("/account", response_model=AccountOut)
async def get_account(user: dict = Depends(require_user)):
    owner_id = user["id"]
    connection = await get_connection_by_owner(owner_id)

    connection_info = None
    if connection:
        try:
            rights = (
                json.loads(connection["rights_json"])
                if connection.get("rights_json")
                else {}
            )
        except (json.JSONDecodeError, TypeError):
            rights = {}

        connection_info = {
            "owner_name": connection.get("owner_name"),
            "owner_username": connection.get("owner_username"),
            "prefix": connection["prefix"],
            "rights": rights,
        }

    mirror = await get_mirror(owner_id)
    mirror_info = {
        "connected": bool(mirror and mirror["is_active"]),
        "username": mirror["bot_username"] if mirror else None,
    }

    return {
        "connection": connection_info,
        "mirror": mirror_info,
        "emoji_status": {
            "granted": await is_emoji_status_granted(owner_id),
            "enabled": await is_emoji_status_enabled(owner_id),
            "style": await get_emoji_status_style(owner_id),
            "styles": await build_styles_payload(owner_id),
        },
        "timezone_offset_minutes": await get_timezone_offset(owner_id),
        "timezone": await get_timezone_name(owner_id),
        "promo_opt_out": await menu_service.promo_opt_out(owner_id),
    }


class PromoOptOut(BaseModel):
    opt_out: bool


@router.post("/account/promo", response_model=PromoOptOut)
async def update_promo(payload: PromoOptOut, user: dict = Depends(require_user)):
    """Отказ от рекламных рассылок (или возврат к ним)."""
    return {
        "opt_out": await menu_service.set_promo_opt_out(user["id"], payload.opt_out)
    }


class TimezoneUpdate(BaseModel):
    # IANA-имя (Intl.DateTimeFormat().resolvedOptions().timeZone) — предпочтительно:
    # учитывает летнее время. Фиксированное смещение — для ручного выбора из списка.
    timezone: str | None = None
    offset_minutes: int | None = None


@router.post("/account/timezone", response_model=TimezoneOut)
async def update_timezone(payload: TimezoneUpdate, user: dict = Depends(require_user)):
    owner_id = user["id"]
    if payload.timezone is not None:
        if not is_valid_timezone(payload.timezone):
            raise HTTPException(status_code=400, detail="Invalid timezone")
        await set_timezone_name(owner_id, payload.timezone)
    elif payload.offset_minutes is not None:
        if not -720 <= payload.offset_minutes <= 840:
            raise HTTPException(status_code=400, detail="Invalid timezone offset")
        await set_timezone_offset(owner_id, payload.offset_minutes)
    else:
        raise HTTPException(
            status_code=422, detail="timezone or offset_minutes required"
        )
    return {
        "offset_minutes": await get_timezone_offset(owner_id),
        "timezone": await get_timezone_name(owner_id),
    }
