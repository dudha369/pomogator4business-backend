"""Согласие с условиями в мини-приложении (задача 42б): экран `terms_required` показывает
ссылки на документы и кнопку «Принимаю». Работает без согласия (`require_user_any`)."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.features.menu import service
from app.features.menu.consent import CONSENT_VERSION, has_consent
from app.platform.api.deps import require_user_any
from config import settings

router = APIRouter()


class ConsentOut(BaseModel):
    accepted: bool
    version: int
    terms_url: str | None
    privacy_url: str | None


async def _out(user_id: int) -> dict:
    return {
        "accepted": await has_consent(user_id),
        "version": CONSENT_VERSION,
        "terms_url": settings.TERMS_URL or None,
        "privacy_url": settings.PRIVACY_URL or None,
    }


@router.get("/consent", response_model=ConsentOut)
async def get_consent(user: dict = Depends(require_user_any)):
    return await _out(user["id"])


@router.post("/consent", response_model=ConsentOut)
async def accept_consent(user: dict = Depends(require_user_any)):
    await service.accept_consent(user["id"])
    return await _out(user["id"])
