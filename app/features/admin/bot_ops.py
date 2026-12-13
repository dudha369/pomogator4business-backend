"""Разделы панели в боте для задачи 30: статистика, здоровье, тарифы, платежи, промокоды,
команды, инструменты. Callbacks `adm:o:<экран>[:арг]`. Тяжёлое (матрица, формы) — кнопка
«Открыть в мини-приложении». Роль проверяется на каждом нажатии (`on_button`), сами
действия — ещё раз свежо в сервисах; опасное — вторым нажатием (`pending`)."""

import contextlib

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, WebAppInfo

from app.features.admin import health, money, pending, plans, screens, tools
from app.features.admin.roles import can
from app.features.admin.screens import button, markup
from app.features.admin.service import AdminError
from app.features.stats import platform as stats
from app.platform.i18n import t
from app.platform.telegram.buttons import button as icon_button
from config import settings

PAGE = 5


async def _edit(message, text: str, kb) -> None:
    with contextlib.suppress(TelegramBadRequest):  # «message is not modified»
        await message.edit_text(text, parse_mode="html", reply_markup=kb)


def _app(loc: str, tab: str) -> list[InlineKeyboardButton]:
    if not settings.WEBAPP_URL:
        return []
    url = f"{settings.WEBAPP_URL.rstrip('/')}/admin?tab={tab}"
    return [
        icon_button(
            t("adm.o.btn.webapp", loc),
            "app",
            web_app=WebAppInfo(url=url),
        )
    ]


def _back(loc: str):
    return screens.back(loc, "o")


def _mb(n: int | None) -> str:
    return "—" if n is None else f"{n / 1048576:.0f}"


async def _home(cq, ctx) -> None:
    loc = ctx.locale
    rows = [
        [
            button(t("adm.o.btn.stats", loc), "adm:o:st"),
            button(t("adm.o.btn.health", loc), "adm:o:hl"),
        ],
        [
            button(t("adm.o.btn.plans", loc), "adm:o:pl"),
            button(t("adm.o.btn.pay", loc), "adm:o:pay"),
        ],
        [
            button(t("adm.o.btn.promo", loc), "adm:o:pr"),
            button(t("adm.o.btn.cmds", loc), "adm:o:cm"),
        ],
    ]
    if can(ctx.role, "maintenance"):
        rows.append([button(t("adm.o.btn.tools", loc), "adm:o:tl")])
    rows.append(screens.back(loc))
    await _edit(cq.message, t("adm.o.home", loc), markup(*rows))
    await cq.answer()


async def _stats(cq, ctx) -> None:
    loc = ctx.locale
    a, f = await stats.activity(30), await stats.funnel(30)
    m, b = await stats.money(30), await stats.breakdown()
    r = a["retention"]
    pct = lambda v: "—" if v is None else f"{v * 100:.0f}%"  # noqa: E731
    text = t(
        "adm.o.stats",
        loc,
        dau=a["dau"],
        wau=a["wau"],
        mau=a["mau"],
        d1=pct(r["d1"]),
        d7=pct(r["d7"]),
        d30=pct(r["d30"]),
        started=f["started"],
        connected=f["connected"],
        caught=f["caught"],
        paid=f["paid"],
        stars=m["stars_paid"],
        refunded=m["stars_refunded"],
        biz=b["connections"]["business"],
        ub=b["connections"]["userbot"],
        mirrors=b["connections"]["mirrors"],
        users=b["users"],
    )
    await _edit(cq.message, text, markup(_app(loc, "stats"), _back(loc)))
    await cq.answer()


async def _health(cq, ctx) -> None:
    loc = ctx.locale
    h = await health.collect()
    bad = [c["name"] for c in h["checks"] if c["status"] != "ok"]
    vt = h["virustotal"]
    text = t(
        "adm.o.health",
        loc,
        status=h["status"],
        build=h["build"][:8] or "—",
        migration=h["migration"],
        repo=h["migration_repo"],
        bad=", ".join(bad) or t("adm.none", loc),
        db=_mb(h["db"]["bytes"]),
        vt=(
            f"{vt['used']}/{vt['limit'] or '∞'}"
            if vt["enabled"]
            else t("adm.none", loc)
        ),
    )
    await _edit(cq.message, text, markup(_app(loc, "health"), _back(loc)))
    await cq.answer()


async def _plans(cq, ctx, plan: str | None = None) -> None:
    """Просмотр «что доступно на тарифе»; правка матрицы — только в мини-приложении."""
    loc = ctx.locale
    if plan not in ("free", "pro", "max"):
        rows = [
            [button(p, f"adm:o:pl:{p}") for p in ("free", "pro", "max")],
            _app(loc, "plans"),
            _back(loc),
        ]
        await _edit(
            cq.message, t("adm.o.plans.pick", loc), markup(*[r for r in rows if r])
        )
        return await cq.answer()
    m = await plans.get_matrix()
    closed = [
        r["feature"] for r in m["rules"] if r["plan"] == plan and not r["enabled"]
    ]
    quota = [
        f"{r['feature']} {r['quota']}/{r['period']}"
        for r in m["rules"]
        if r["plan"] == plan and r["enabled"] and r["quota"]
    ]
    lim = [
        f"{x['metric']}={'∞' if x['value'] is None else x['value']}"
        for x in m["limits"]
        if x["plan"] == plan and x["kind"] != "window"
    ]
    text = t(
        "adm.o.plan",
        loc,
        plan=plan,
        closed=", ".join(closed) or t("adm.none", loc),
        quota=", ".join(quota) or t("adm.none", loc),
        limits=", ".join(lim),
    )
    await _edit(cq.message, text, markup(_app(loc, "plans"), screens.back(loc, "o:pl")))
    await cq.answer()


async def _payments(cq, ctx, offset: str = "0") -> None:
    loc = ctx.locale
    off = int(offset) if offset.isdigit() else 0
    rows_db = await money.payments(offset=off, limit=PAGE + 1)
    page = rows_db[:PAGE]
    lines = [
        f"#{p['id']} {p['owner_id']} · {p['plan']}/{p['period']} · {p['amount']}★"
        f"{' ↩' if p['status'] == 'refunded' else ''}"
        for p in page
    ] or [t("adm.none", loc)]
    kb = []
    if can(ctx.role, "refund"):
        kb += [
            [button(t("adm.o.btn.refund", loc, id=p["id"]), f"adm:o:rf:{p['id']}")]
            for p in page
            if p["status"] == "paid"
        ]
    nav = []
    if off:
        nav.append(button("‹", f"adm:o:pay:{max(off - PAGE, 0)}"))
    if len(rows_db) > PAGE:
        nav.append(button("›", f"adm:o:pay:{off + PAGE}"))
    kb += [nav, _app(loc, "payments"), _back(loc)]
    await _edit(
        cq.message,
        t("adm.o.pay", loc, rows="\n".join(lines)),
        markup(*[r for r in kb if r]),
    )
    await cq.answer()


async def _promo(cq, ctx) -> None:
    loc = ctx.locale
    codes = (await money.promo_list())[:PAGE]
    lines = [
        f"<code>{c['code']}</code> {c['plan']} {c['days']}д · {c['used']}/{c['used'] + c['uses_left']}"
        for c in codes
    ] or [t("adm.none", loc)]
    kb = []
    if can(ctx.role, "promo"):
        kb += [
            [button(t("adm.o.btn.off", loc, code=c["code"]), f"adm:o:pd:{c['code']}")]
            for c in codes
            if c["uses_left"] > 0
        ]
    kb += [_app(loc, "promo"), _back(loc)]
    await _edit(
        cq.message,
        t("adm.o.promo", loc, rows="\n".join(lines)),
        markup(*[r for r in kb if r]),
    )
    await cq.answer()


async def _commands(cq, ctx, module: str | None = None, offset: str = "0") -> None:
    """Скрыть/показать модуль одним нажатием; выключение для всех (с причиной) — в приложении."""
    loc = ctx.locale
    if module and can(ctx.role, "commands_edit"):
        cur = next(
            (c for c in await plans.list_commands() if c["module"] == module), None
        )
        if cur and not cur["disabled"]:
            await plans.set_command(
                ctx.user_id,
                module,
                hidden=not cur["hidden"],
                disabled=False,
                reason=None,
                badge=cur["badge"],
                description=cur["description"],
            )
    off = int(offset) if offset.isdigit() else 0
    items = await plans.list_commands()
    page = items[off : off + 8]
    kb = [
        [
            button(
                f"{'🙈' if c['hidden'] else '👁'}{'⛔' if c['disabled'] else ''} {c['module']}",
                f"adm:o:cm:{c['module']}:{off}",
            )
        ]
        for c in page
    ]
    nav = []
    if off:
        nav.append(button("‹", f"adm:o:cm::{max(off - 8, 0)}"))
    if off + 8 < len(items):
        nav.append(button("›", f"adm:o:cm::{off + 8}"))
    kb += [nav, _app(loc, "commands"), _back(loc)]
    await _edit(cq.message, t("adm.o.cmds", loc), markup(*[r for r in kb if r]))
    await cq.answer()


async def _tools(cq, ctx, name: str | None = None) -> None:
    loc = ctx.locale
    if name == "cc":
        await tools.clear_caches(ctx.user_id)
        return await cq.answer(t("adm.done", loc))
    if name == "tn":
        sent = await tools.test_notice(ctx.user_id)
        return await cq.answer(t("adm.o.test_sent", loc, sent=sent))
    if name in ("rt", "bf"):  # тяжёлое: вторым нажатием
        token = pending.put(
            ctx.user_id, "ops_retention" if name == "rt" else "ops_backfill"
        )
        await _edit(
            cq.message,
            *screens.confirm(t(f"adm.o.confirm.{name}", loc), token, loc, "o:tl"),
        )
        return await cq.answer()
    rows = [
        [
            button(t("adm.o.btn.cc", loc), "adm:o:tl:cc"),
            button(t("adm.o.btn.tn", loc), "adm:o:tl:tn"),
        ],
        [
            button(t("adm.o.btn.rt", loc), "adm:o:tl:rt"),
            button(t("adm.o.btn.bf", loc), "adm:o:tl:bf"),
        ],
        _back(loc),
    ]
    await _edit(cq.message, t("adm.o.tools", loc), markup(*rows))
    await cq.answer()


async def _ask(cq, ctx, action: str, text_key: str, **payload) -> None:
    token = pending.put(ctx.user_id, action, **payload)
    await _edit(
        cq.message,
        *screens.confirm(t(text_key, ctx.locale, **payload), token, ctx.locale, "o"),
    )
    await cq.answer()


_ACTIONS = {
    "h": _home,
    "st": _stats,
    "hl": _health,
    "pl": _plans,
    "pay": _payments,
    "pr": _promo,
    "cm": _commands,
    "tl": _tools,
}


async def route(cq, ctx, action: str = "h", *args) -> None:
    if action == "rf":
        if not can(ctx.role, "refund"):
            raise AdminError("forbidden")
        return await _ask(
            cq, ctx, "ops_refund", "adm.o.confirm.refund", id=int(args[0])
        )
    if action == "pd":
        if not can(ctx.role, "promo"):
            raise AdminError("forbidden")
        return await _ask(cq, ctx, "ops_promo_off", "adm.o.confirm.promo", code=args[0])
    handler = _ACTIONS.get(action)
    if handler is None:
        return await cq.answer()
    if action == "tl" and not can(ctx.role, "maintenance"):
        raise AdminError("forbidden")
    await handler(cq, ctx, *args)


async def confirmed(cq, ctx, action: dict) -> None:
    """Исполняет подтверждённое действие (вызывает `bot._ok`); сервисы проверяют роль заново."""
    name = action["action"]
    if name == "ops_refund":
        result = await money.refund_payment(cq.bot, ctx.user_id, action["id"])
        await cq.answer(
            t(f"adm.o.refund.{result}", ctx.locale), show_alert=result != "ok"
        )
        return await _payments(cq, ctx)
    if name == "ops_promo_off":
        await money.disable_promo(ctx.user_id, action["code"])
        await cq.answer(t("adm.done", ctx.locale))
        return await _promo(cq, ctx)
    if name == "ops_retention":
        await tools.run_retention(ctx.user_id)
    elif name == "ops_backfill":
        await tools.run_backfill(ctx.user_id)
    await cq.answer(t("adm.done", ctx.locale))
    return await _tools(cq, ctx)
