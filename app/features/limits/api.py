"""Тариф владельца и его лимиты (только чтение)."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.features.limits.overview import overview
from app.platform.api.deps import require_user

router = APIRouter()


class LimitOut(BaseModel):
    metric: str
    limit: int | None  # None — без ограничений
    used: int | None  # None — для метрики пока не считается
    period: Literal["day", "current", "plan"]


class PlanOut(BaseModel):
    plan: str
    source: str
    expires_at: int | None
    is_admin: bool
    test: bool  # подмена тарифа администратором (режим тестирования)
    limits: list[LimitOut]


@router.get("/plan", response_model=PlanOut)
async def get_plan(user: dict = Depends(require_user)):
    return await overview(user["id"])
