"""REST задачи 30: тарифы, команды, деньги, статистика, здоровье (`/api/admin/*`).

Права: просмотр — любая роль; правки — `plans_edit`, `refund`, `promo`, `commands_edit`,
`maintenance` (см. `roles.PERMS`). Опасное принимается только с `confirm=true`."""

from fastapi import APIRouter, Depends, Query

from app.features.admin import health, money, plans, tools
from app.features.admin import schemas as s
from app.features.admin import schemas_plans as p
from app.features.admin.api import Staff, _confirmed, _run, need
from app.features.stats import platform as stats
from app.platform.api.errors import ApiErrorCode, api_error

router = APIRouter()

DEP_VIEW = Depends(need("view"))
DEP_PLANS = Depends(need("plans_edit"))
DEP_REFUND = Depends(need("refund"))
DEP_PROMO = Depends(need("promo"))
DEP_COMMANDS = Depends(need("commands_edit"))
DEP_TOOLS = Depends(need("maintenance"))


# --- матрица ---------------------------------------------------------------------------
@router.get("/admin/plans/matrix", response_model=p.AdminMatrixOut)
async def get_matrix(_: Staff = DEP_VIEW):
    return await plans.get_matrix()


@router.put("/admin/plans/matrix", response_model=p.AdminMatrixSaveOut)
async def put_matrix(body: p.AdminMatrixIn, who: Staff = DEP_PLANS):
    return await _run(
        plans.save_matrix(
            who.id,
            [r.model_dump() for r in body.features],
            [r.model_dump() for r in body.limits],
            body.confirm,
        )
    )


# --- пользователь ----------------------------------------------------------------------
@router.post("/admin/users/{user_id}/plan/grant", response_model=p.AdminGrantOut)
async def grant_plan(user_id: int, body: p.AdminGrantIn, who: Staff = DEP_REFUND):
    plan, expires = await _run(plans.grant_plan(who.id, user_id, body.plan, body.days))
    return {"plan": plan, "expires_at": expires}


@router.post("/admin/users/{user_id}/plan/revoke", response_model=s.AdminOkOut)
async def revoke_plan(user_id: int, body: s.AdminConfirm, who: Staff = DEP_PLANS):
    _confirmed(body)
    await _run(plans.revoke_plan(who.id, user_id))
    return {"ok": True}


@router.get("/admin/users/{user_id}/limits", response_model=list[p.AdminOwnerLimitOut])
async def owner_limits(user_id: int, _: Staff = DEP_VIEW):
    return await plans.owner_limits(user_id)


@router.put("/admin/users/{user_id}/limits/{metric}", response_model=s.AdminOkOut)
async def put_owner_limit(
    user_id: int, metric: str, body: p.AdminOwnerLimitIn, who: Staff = DEP_PLANS
):
    await _run(plans.set_owner_limit(who.id, user_id, metric, body.value, body.until))
    return {"ok": True}


@router.delete("/admin/users/{user_id}/limits/{metric}", response_model=s.AdminOkOut)
async def delete_owner_limit(user_id: int, metric: str, who: Staff = DEP_PLANS):
    return {"ok": await _run(plans.clear_owner_limit(who.id, user_id, metric))}


# --- команды ---------------------------------------------------------------------------
@router.get("/admin/commands", response_model=list[p.AdminCommandOut])
async def list_commands(_: Staff = DEP_VIEW):
    return await plans.list_commands()


@router.put("/admin/commands/{module}", response_model=s.AdminOkOut)
async def put_command(module: str, body: p.AdminCommandIn, who: Staff = DEP_COMMANDS):
    if body.disabled:
        _confirmed(
            s.AdminConfirm(confirm=body.confirm)
        )  # выключение для всех — опасное
    await _run(
        plans.set_command(
            who.id,
            module,
            hidden=body.hidden,
            disabled=body.disabled,
            reason=body.reason,
            badge=body.badge,
            description=body.description,
        )
    )
    return {"ok": True}


# --- платежи, промокоды, рефералы --------------------------------------------------------
@router.get("/admin/payments", response_model=list[p.AdminPaymentOut])
async def list_payments(
    user_id: int | None = None,
    charge_id: str | None = Query(default=None, max_length=128),
    status: str | None = Query(default=None, pattern="^(paid|refunded)$"),
    plan: str | None = Query(default=None, pattern="^(pro|max)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
    _: Staff = DEP_VIEW,
):
    return await money.payments(
        owner_id=user_id,
        charge_id=charge_id,
        status=status,
        plan=plan,
        offset=offset,
        limit=limit,
    )


@router.get("/admin/payments/summary", response_model=p.AdminPaymentsSummaryOut)
async def payments_summary(
    days: int = Query(default=30, ge=1, le=365), _: Staff = DEP_VIEW
):
    return await stats.money(days)


@router.post("/admin/payments/{payment_id}/refund", response_model=p.AdminRefundOut)
async def refund_payment(
    payment_id: int, body: s.AdminConfirm, who: Staff = DEP_REFUND
):
    _confirmed(body)
    from bot_instance import bot

    return {"result": await _run(money.refund_payment(bot, who.id, payment_id))}


@router.get("/admin/promo", response_model=list[p.AdminPromoOut])
async def list_promo(_: Staff = DEP_VIEW):
    return await money.promo_list()


@router.post("/admin/promo", response_model=s.AdminOkOut)
async def create_promo(body: p.AdminPromoIn, who: Staff = DEP_PROMO):
    await _run(
        money.create_promo(
            who.id, body.code, body.plan, body.days, body.uses, body.valid_days
        )
    )
    return {"ok": True}


@router.delete("/admin/promo/{code}", response_model=s.AdminOkOut)
async def disable_promo(code: str, who: Staff = DEP_PROMO):
    await _run(money.disable_promo(who.id, code))
    return {"ok": True}


@router.get("/admin/referrals", response_model=list[p.AdminReferrerOut])
async def referrals(_: Staff = DEP_VIEW):
    return await money.top_referrers()


@router.post("/admin/referrals/{referrer_id}/cancel", response_model=p.AdminCountOut)
async def cancel_referrals(
    referrer_id: int, body: s.AdminConfirm, who: Staff = DEP_PROMO
):
    _confirmed(body)
    return {"count": await _run(money.cancel_referral_rewards(who.id, referrer_id))}


# --- статистика и здоровье ----------------------------------------------------------------
@router.get("/admin/stats", response_model=p.AdminStatsOut)
async def get_stats(days: int = Query(default=30, ge=7, le=90), _: Staff = DEP_VIEW):
    return {
        "days": days,
        "activity": await stats.activity(days),
        "funnel": await stats.funnel(days),
        "breakdown": await stats.breakdown(),
        "commands": await stats.commands(days),
        "money": await stats.money(days),
    }


@router.get("/admin/health", response_model=p.AdminHealthOut)
async def get_health(_: Staff = DEP_VIEW):
    return await health.collect()


_TOOLS = {
    "retention": tools.run_retention,
    "backfill": tools.run_backfill,
    "clear-caches": tools.clear_caches,
    "test-notice": tools.test_notice,
}


@router.post("/admin/tools/{name}", response_model=p.AdminToolOut)
async def run_tool(name: str, body: s.AdminConfirm, who: Staff = DEP_TOOLS):
    if name not in _TOOLS:
        raise api_error(404, ApiErrorCode.not_found)
    _confirmed(body)
    result = await _run(_TOOLS[name](who.id))
    return {
        "ok": True,
        "detail": result if isinstance(result, int) else len(result or {}) or None,
    }
