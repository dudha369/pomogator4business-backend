"""Раздел «Тест» панели в боте (задача 37): callbacks `adm:t:<действие>`.

Подключается из `bot.py`: `route` — обработчик `adm:t:*`, `confirmed` — исполнение действий
после «второго нажатия» (`adm:ok:<токен>`). Действия только над собой: id берётся из
`cq.from_user`, в callback_data целей нет. Роль проверена `on_button` на каждом нажатии,
а `testing.*` проверяют её ещё раз (свежо)."""

import contextlib

from aiogram.exceptions import TelegramBadRequest

from app.features.admin import pending, screens, test_actions, test_state, testing
from app.features.admin.roles import can
from app.features.admin.screens import button, markup
from app.features.admin.service import AdminError
from app.platform.i18n import t


async def _edit(message, text: str, kb) -> None:
    with contextlib.suppress(TelegramBadRequest):  # «message is not modified»
        await message.edit_text(text, parse_mode="html", reply_markup=kb)


def _need(ctx) -> None:
    if not can(ctx.role, "test"):
        raise AdminError("forbidden")


async def _home(cq, ctx) -> None:
    info = await testing.status(ctx.user_id)
    loc = ctx.locale
    plan = (
        t(
            "adm.test.plan_on",
            loc,
            plan=info["plan"],
            until=screens.utc(info["plan_until"]),
        )
        if info["plan"]
        else t("adm.test.plan_none", loc)
    )
    sim = ", ".join(
        t(f"adm.test.sim.{n}.{s}", loc) for n, s in info["sim"].items()
    ) or t("adm.none", loc)
    text = t("adm.test.home", loc, plan=plan, sim=sim, **info["reset"])
    rows = [
        [button(t("adm.test.btn.plan", loc), "adm:t:p")],
        [button(t("adm.test.btn.sim", loc), "adm:t:s")],
        [button(t("adm.test.btn.notify", loc), "adm:t:n")],
        [
            button(t("adm.test.btn.onboarding", loc), "adm:t:o"),
            button(t("adm.test.btn.reset", loc), "adm:t:r"),
        ],
        [button(t("bc.btn.dry_entry", loc), "adm:b")],  # dry-run рассылки (задача 31)
        screens.back(loc),
    ]
    await _edit(cq.message, text, markup(*rows))
    await cq.answer()


async def _plan(cq, ctx, plan: str | None = None, hours: str | None = None) -> None:
    loc = ctx.locale
    if plan == "off":
        await testing.clear_plan(ctx.user_id)
        return await _home(cq, ctx)
    if plan and hours and hours.isdigit():
        await testing.set_plan(ctx.user_id, plan, int(hours))
        return await _home(cq, ctx)
    rows = [
        [
            button(f"{name} · {h} {t('adm.test.hours', loc)}", f"adm:t:p:{name}:{h}")
            for h in test_state.DURATIONS_HOURS
        ]
        for name in test_state.TEST_PLANS
    ]
    rows += [[button(t("adm.test.btn.plan_off", loc), "adm:t:p:off")], _back_home(loc)]
    await _edit(cq.message, t("adm.test.plan.pick", loc), markup(*rows))
    await cq.answer()


async def _sim(cq, ctx, name: str | None = None, state: str | None = None) -> None:
    loc = ctx.locale
    if name == "off":
        await testing.clear_sim(ctx.user_id)
        return await _home(cq, ctx)
    if name and state:
        await testing.set_sim(ctx.user_id, name, state)
        return await _home(cq, ctx)
    rows = [
        [button(t(f"adm.test.sim.{n}.{s}", loc), f"adm:t:s:{n}:{s}")]
        for n, states in test_state.SIM_STATES.items()
        for s in states
    ]
    rows += [[button(t("adm.test.btn.sim_off", loc), "adm:t:s:off")], _back_home(loc)]
    await _edit(cq.message, t("adm.test.sim.pick", loc), markup(*rows))
    await cq.answer()


def _back_home(loc: str):
    return screens.back(loc, "t")


async def _notify(cq, ctx) -> None:
    sent, _failed = await test_actions.send_samples(cq.bot, ctx.user_id)
    await cq.answer(t("adm.test.notify.done", ctx.locale, sent=sent))


async def _ask(cq, ctx, action: str) -> None:
    """Опасное — вторым нажатием: токен хранится на сервере (`pending`)."""
    loc = ctx.locale
    if action == "test_reset":
        preview = await testing.reset_preview(ctx.user_id)
        text = t("adm.test.confirm.reset", loc, **preview)
    else:
        text = t("adm.test.confirm.onboarding", loc)
    token = pending.put(ctx.user_id, action)
    await _edit(cq.message, *screens.confirm(text, token, loc, "t"))
    await cq.answer()


async def _close(cq, ctx) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await cq.message.delete()
    await cq.answer()


_ACTIONS = {
    "h": _home,
    "p": _plan,
    "s": _sim,
    "n": _notify,
    "x": _close,
}


async def route(cq, ctx, action: str = "h", *args) -> None:
    _need(ctx)
    if action == "o":
        return await _ask(cq, ctx, "test_onboarding")
    if action == "r":
        return await _ask(cq, ctx, "test_reset")
    handler = _ACTIONS.get(action)
    if handler is None:
        return await cq.answer()
    await handler(cq, ctx, *args)


async def confirmed(cq, ctx, name: str) -> None:
    """Исполняет подтверждённое действие раздела «Тест» (вызывает `bot._ok`)."""
    _need(ctx)
    if name == "test_reset":
        await test_actions.reset_data(ctx.user_id)
        await cq.answer(t("adm.done", ctx.locale))
        return await _home(cq, ctx)
    # test_onboarding: сбросить и сразу показать первый экран, как после /start
    from app.features.menu import bot as menu_bot

    await testing.reset_onboarding(ctx.user_id)
    await cq.answer(t("adm.done", ctx.locale))
    await menu_bot.start_flow(cq.message, cq.from_user, ctx.state, cq.bot)
