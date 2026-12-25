"""Оформление СВОЕГО профиля для будущего редактора аватарок (Bot API, юзербот не нужен)."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.platform.api.deps import require_user
from bot_instance import bot

router = APIRouter()
logger = logging.getLogger("bot.profile.api")


class GiftColors(BaseModel):
    model_custom_emoji_id: str
    symbol_custom_emoji_id: str
    light_theme_main_color: int
    light_theme_other_colors: list[int]
    dark_theme_main_color: int
    dark_theme_other_colors: list[int]


class AppearanceOut(BaseModel):
    accent_color_id: int | None
    background_custom_emoji_id: str | None
    profile_accent_color_id: int | None
    profile_background_custom_emoji_id: str | None
    emoji_status_custom_emoji_id: str | None
    unique_gift_colors: GiftColors | None


@router.get("/profile/appearance", response_model=AppearanceOut)
async def get_appearance(user: dict = Depends(require_user)):
    try:
        chat = await bot.get_chat(user["id"])
    except Exception as exc:
        logger.warning("Оформление профиля не получено (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail={"reason": "profile_unavailable"}
        ) from exc
    colors = chat.unique_gift_colors
    return {
        **{
            f: getattr(chat, f)
            for f in AppearanceOut.model_fields
            if f != "unique_gift_colors"
        },
        "unique_gift_colors": colors.model_dump() if colors else None,
    }
