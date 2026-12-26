"""Экраны «Зеркало», «Юзербот» и «Тариф» (Меню.3)."""

import html
from datetime import UTC, datetime

from app.features.billing.models import BillingState
from app.features.limits import service as limit_service
from app.features.limits.overview import overview
from app.features.limits.plans import MB, METRICS, PLAN_NAMES, limit_for
from app.features.menu import keyboards as k
from app.features.menu import service
from app.features.menu.screens import Ctx, Screen
from app.features.menu.service import State
from app.platform.i18n import t


def _date(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, UTC).strftime("%d.%m.%Y")


# --- зеркало --------------------------------------------------------------------------


async def mirror(ctx: Ctx) -> Screen:
    from app.features.limits import plans
    from app.features.limits import service as limits
    from app.features.mirror.queries import get_mirror

    loc = ctx.locale
    st = await service.mirror_status(ctx.owner_id)
    row = await get_mirror(ctx.owner_id)
    text = t("menu.mirror.info", loc)
    limit = plans.limit_for(
        (await limits.effective_plan_of(ctx.owner_id))["plan"], "mirrors"
    )
    if limit is not None:
        used = 1 if st.state is not State.off else 0
        text += t("menu.mirror.limit", loc, used=used, limit=limit)
    if st.state is State.off:
        return text, k.kb(
            [k.btn(loc, "menu.btn.mirror_add", "m:mirror:add", "add", "primary")],
            k.back(loc),
        )
    name = html.escape(
        (row or {}).get("bot_username") or t("menu.mirror.name_unknown", loc)
    )
    text += t(f"menu.mirror.{st.state}", loc, username=name)
    if row and row.get("created_at"):
        text += t("menu.mirror.since", loc, date=_date(row["created_at"]))
    return text, k.kb(
        [
            k.btn(loc, "menu.btn.mirror_check", "m:mirror:check", "refresh"),
            k.btn(loc, "menu.btn.mirror_replace", "m:mirror:add", "mirror"),
        ],
        [k.btn(loc, "menu.btn.mirror_off", "m:mirror:off", "power_off", "danger")],
        k.back(loc),
    )


async def mirror_off(ctx: Ctx) -> Screen:
    """Подтверждение отключения зеркала."""
    from app.features.mirror.queries import get_mirror

    loc = ctx.locale
    row = await get_mirror(ctx.owner_id)
    if not row:
        return await mirror(ctx)
    name = html.escape(row.get("bot_username") or t("menu.mirror.name_unknown", loc))
    return t("menu.mirror.confirm_off", loc, username=name), k.kb(
        [k.btn(loc, "menu.btn.mirror_off_yes", "m:mirror:yes", "power_off", "danger")],
        [k.btn(loc, "menu.btn.cancel", "m:mirror", "cancel")],
    )


# --- юзербот --------------------------------------------------------------------------


async def userbot(ctx: Ctx) -> Screen:
    """Экран юзербота внутри меню: то же состояние и кнопки входа, что у `/userbot`."""
    from app.features.userbot.bot import status_view

    return await status_view(ctx.owner_id, ctx.locale)


# --- тариф ----------------------------------------------------------------------------

_PLAN_NAMES = ("free", "pro", "max", "admin")


def _value(metric: str, limit: int, used: int | None, loc: str) -> str:
    """Строка значения лимита: «2 из 3», «100 МБ», «14 дн.»."""
    if metric.startswith("retention"):
        return t("menu.plan.days", loc, n=limit)
    if metric.endswith("_minutes"):
        return t("menu.plan.minutes", loc, n=limit)
    unit = f" {t('limits.unit.mb', loc)}" if metric.endswith("_bytes") else ""
    scale = MB if unit else 1
    cap = f"{limit / scale:g}{unit}"
    if used is None:
        return cap
    return t("menu.plan.of", loc, used=f"{used / scale:g}", limit=cap)


def _cap(metric: str, limit: int | None, loc: str) -> str:
    """Короткое значение для сравнения тарифов."""
    return "∞" if limit is None else _value(metric, limit, None, loc)


async def _comparison(loc: str) -> str:
    """Числа берутся из действующих лимитов (таблица админки > env > код)."""
    await limit_service.refresh_db_limits()
    lines = []
    for metric in METRICS:
        values = " / ".join(
            _cap(metric, limit_for(plan, metric), loc) for plan in PLAN_NAMES
        )
        lines.append(f"{t(f'menu.plan.short.{metric}', loc)}: <b>{values}</b>")
    return t("menu.plan.compare", loc, lines="\n".join(lines))


async def plan(ctx: Ctx) -> Screen:
    loc = ctx.locale
    data = await overview(ctx.owner_id)
    name = "admin" if data["is_admin"] else data["plan"]
    label = (
        t(f"menu.plan.name.{name}", loc) if name in _PLAN_NAMES else html.escape(name)
    )
    text = t("menu.plan.title", loc, plan=label)
    if data["expires_at"]:
        text += t("menu.plan.until", loc, date=_date(data["expires_at"]))
    if data["is_admin"]:
        text += "\n\n" + t("menu.plan.admin", loc)
    else:
        lines = [
            t(
                "menu.plan.line",
                loc,
                label=t(f"menu.plan.short.{item['metric']}", loc),
                value=_value(item["metric"], item["limit"], item["used"], loc),
            )
            for item in data["limits"]
            if item["limit"] is not None
        ]
        if lines:
            text += "\n\n" + t("menu.plan.limits", loc) + "\n" + "\n".join(lines)
    text += "\n\n" + await _comparison(loc)
    rows = [
        [k.btn(loc, "billing.btn.buy", "bill:menu", "buy", "success")],
        [k.btn(loc, "billing.btn.ref", "bill:ref", "users")],
    ]
    state = await BillingState.get_or_none(owner_id=ctx.owner_id)
    if state and state.sub_charge_id:
        rows.append([k.btn(loc, "billing.btn.cancel", "bill:sub", "power_off")])
    return text, k.kb(*rows, k.back(loc))
