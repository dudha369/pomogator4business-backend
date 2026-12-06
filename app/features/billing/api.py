"""Тариф в мини-приложении: цены, счёт, промокод, подписка, приглашения."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.features.billing import prices, referrals, refund
from app.features.billing.invoice import create_link
from app.features.billing.models import BillingState
from app.features.billing.start import promo_text
from app.platform.api.deps import require_user
from app.platform.api.errors import ApiErrorCode, api_error
from config import settings
from db.models.user_locale import get_locale

router = APIRouter()
Plan = Literal["pro", "max"]
Period = Literal["day", "week", "month"]


class OfferOut(BaseModel):
    plan: Plan
    period: Period
    stars: int
    days: int
    subscription: bool  # месяц — подписка с автопродлением


class ReferralOut(BaseModel):
    link: str
    invited: int
    activated: int
    rewarded: int
    reward_days: int


class BillingOut(BaseModel):
    offers: list[OfferOut]
    has_subscription: bool
    referral: ReferralOut


class InvoiceIn(BaseModel):
    plan: Plan
    period: Period


class InvoiceOut(BaseModel):
    url: str


class PromoIn(BaseModel):
    code: str


class PromoOut(BaseModel):
    ok: bool
    message: (
        str  # готовый текст на языке пользователя (иначе фронтенд дублировал бы ключи)
    )


class OkOut(BaseModel):
    ok: bool


def _bot():
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    return bot


@router.get("/billing", response_model=BillingOut)
async def get_billing(user: dict = Depends(require_user)):
    me = await _bot().me()
    info = await referrals.stats(user["id"])
    state = await BillingState.get_or_none(owner_id=user["id"])
    return {
        "offers": [
            {
                "plan": plan,
                "period": period,
                "stars": stars,
                "days": prices.PERIOD_DAYS[period],
                "subscription": period == "month",
            }
            for (plan, period), stars in prices.PRICES.items()
        ],
        "has_subscription": bool(state and state.sub_charge_id),
        "referral": {
            "link": f"https://t.me/{me.username}?start={info['code']}",
            "invited": info["invited"],
            "activated": info["activated"],
            "rewarded": info["rewarded"],
            "reward_days": settings.REFERRAL_REWARD_DAYS,
        },
    }


@router.post("/billing/invoice", response_model=InvoiceOut)
async def post_invoice(payload: InvoiceIn, user: dict = Depends(require_user)):
    locale = await get_locale(user["id"])
    url = await create_link(_bot(), user["id"], payload.plan, payload.period, locale)
    return {"url": url}


@router.post("/billing/promo", response_model=PromoOut)
async def post_promo(payload: PromoIn, user: dict = Depends(require_user)):
    text = await promo_text(user["id"], payload.code)
    return {"ok": text.startswith("🎁"), "message": text}


@router.post("/billing/subscription/cancel", response_model=OkOut)
async def post_cancel(user: dict = Depends(require_user)):
    if not await refund.cancel_subscription(_bot(), user["id"]):
        raise api_error(409, ApiErrorCode.start_failed)
    return {"ok": True}
