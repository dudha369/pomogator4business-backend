"""Экраны панели в боте: (текст HTML, клавиатура). Все значения из пользовательских данных
(имя, username, причина, заметка) экранируются."""

import html
from datetime import UTC, datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.features.admin import flags, rich, users
from app.features.admin.roles import can
from app.features.ops.notify import fmt_time
from app.platform.i18n import t
from config import settings

LABELS = ("vip", "beta", "suspicious")
BAN_DURATIONS = {"1h": 3600, "1d": 86400, "7d": 7 * 86400, "perm": None}
MT_PRESETS = {"30": 30, "120": 120, "360": 360, "0": None}


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def markup(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def utc(ts: int | None) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m.%Y %H:%M") if ts else ""


def back(locale: str, to: str = "main") -> list[InlineKeyboardButton]:
    return [button(t("adm.btn.back", locale), f"adm:{to}")]


async def main(role: str, locale: str):
    o = await users.overview()
    m = await flags.maintenance()
    access = await flags.access()
    off = [
        t(f"adm.fn.{n}", locale)
        for n in flags.FEATURES
        if (await flags.feature(n))["mode"] != "on"
    ]
    if m is None:
        maintenance = t("adm.none", locale)
    else:
        kind = t(f"adm.mt.{m.mode}", locale) + (
            "" if m.active else f" ({t('adm.mt.planned', locale)})"
        )
        maintenance = kind + (
            t("adm.mt.until", locale, until=utc(m.until)) if m.until else ""
        )
    states = {
        "adm.rich.maintenance": maintenance,
        "adm.rich.access": t(f"adm.access.{access['mode']}", locale),
        "adm.rich.features": ", ".join(off) or t("adm.none", locale),
    }
    role_name = t(f"adm.role.{role}", locale)
    html_text = t(
        "adm.main",
        locale,
        role=role_name,
        users=o["users"],
        new=o["new_24h"],
        dau=o["dau"],
        wau=o["wau"],
        mau=o["mau"],
        banned=o["banned"],
        business=o["business"],
        pro=o["paid_pro"],
        max=o["paid_max"],
        entries=o["archive_entries"],
        mb=round(o["archive_bytes"] / 1024 / 1024),
        maintenance=maintenance,
        access=states["adm.rich.access"],
        features=states["adm.rich.features"],
    )
    text = rich.Panel(html_text, rich.summary(locale, role_name, o, states))

    def item(key: str, data: str) -> InlineKeyboardButton:
        return button(t(key, locale), data)

    rows = [
        [item("adm.btn.users", "adm:users"), item("adm.btn.admins", "adm:am")],
    ]
    senior = [
        (can(role, "maintenance"), "adm.btn.maintenance", "adm:mt"),
        (can(role, "features"), "adm.btn.features", "adm:ft"),
        (can(role, "access"), "adm.btn.access", "adm:ac"),
    ]
    rows.append([item(k, d) for ok, k, d in senior if ok])
    rows.append([item("adm.btn.ops", "adm:o"), item("adm.btn.audit", "adm:log")])
    last = [item("bc.btn.section", "adm:b")]  # рассылки (задача 31)
    if can(role, "test"):
        last.append(item("adm.btn.test", "adm:t"))
    rows.append(last)
    if can(role, "amnesty") and o["banned"]:
        rows.append([button(t("adm.btn.amnesty", locale), "adm:amn")])
    if settings.WEBAPP_URL:
        rows.append(
            [
                InlineKeyboardButton(
                    text=t("adm.btn.webapp", locale),
                    web_app=WebAppInfo(url=f"{settings.WEBAPP_URL.rstrip('/')}/admin"),
                )
            ]
        )
    return text, markup(*[r for r in rows if r])


async def card(user_id: int, role: str, locale: str):
    c = await users.card(user_id)
    if c is None:
        return None
    active = next((b for b in c["bans"] if b["active"]), None)
    if active:
        details = (
            t("adm.card.reason", locale, reason=esc(active["reason"]))
            if active["reason"]
            else ""
        )
        details += (
            t("adm.card.until", locale, until=utc(active["until"]))
            if active["until"]
            else t("adm.card.forever", locale)
        )
        status = t("adm.card.banned", locale, details=details)
    else:
        status = t("adm.card.ok", locale)
    conn = c["connections"]
    dash = "—"
    plan = c["plan"]["plan"] + (
        f" ({utc(c['plan']['expires_at'])})" if c["plan"]["expires_at"] else ""
    )
    text = t(
        "adm.card",
        locale,
        name=esc(c["name"] or dash),
        username=f"@{esc(c['username'])}" if c["username"] else "",
        id=user_id,
        role=t(f"adm.role.{c['role']}", locale) if c["role"] else dash,
        first=fmt_time(c["first_seen"]),
        last=fmt_time(c["last_seen"]),
        source=esc(c["source"] or dash),
        lang=c["locale"] or dash,
        plan=esc(plan),
        business=(
            dash
            if not conn["business"]
            else ("✓" if conn["business"]["enabled"] else "✗")
        ),
        userbot=dash if not conn["userbot"] else esc(conn["userbot"]["status"]),
        mirror=(
            dash if not conn["mirror"] else ("✓" if conn["mirror"]["running"] else "✗")
        ),
        alerts=esc(", ".join(a["code"] for a in c["alerts"][:6]) or dash),
        labels=esc(", ".join(c["labels"]) or dash),
        warns=len(c["warnings"]),
        status=status,
        note=esc(c["note"] or dash),
    )
    from app.features.security.screens import card_block

    text += await card_block(user_id, locale, c["freeze"], c["security"])
    rows = []
    first = []
    if can(role, "warn"):
        first.append(button(t("adm.btn.warn", locale), f"adm:warn:{user_id}"))
    if c["role"] is None:  # персонал банить нельзя
        perm, key = ("unban", "unban") if active else ("ban", "ban")
        if can(role, perm):
            first.append(button(t(f"adm.btn.{key}", locale), f"adm:{key}:{user_id}"))
    if first:
        rows.append(first)
    if c["role"] is None and can(role, "freeze"):
        freeze_btn = (
            button(t("sec.btn.unfreeze", locale), f"sec:un:{user_id}")
            if c["freeze"]
            else button(
                t("sec.btn.freeze", locale, hours=settings.SECURITY_FREEZE_HOURS),
                f"sec:fr:{user_id}",
            )
        )
        rows.append([freeze_btn])
    rows.append(
        [
            button(
                ("✓ " if label in c["labels"] else "") + label,
                f"adm:lab:{user_id}:{label}",
            )
            for label in LABELS
        ]
    )
    rows.append([button(t("adm.btn.note", locale), f"adm:note:{user_id}")])
    if can(role, "connections"):
        if conn["userbot"]:
            rows.append(
                [button(t("adm.btn.disconnect_userbot", locale), f"adm:cu:{user_id}")]
            )
        if conn["mirror"]:
            rows.append(
                [button(t("adm.btn.disconnect_mirror", locale), f"adm:cm:{user_id}")]
            )
        rows.append(
            [
                button(t("adm.btn.reset_alerts", locale), f"adm:ra:{user_id}"),
                button(t("adm.btn.reset_counters", locale), f"adm:rc:{user_id}"),
            ]
        )
    rows.append(
        [
            button(t("adm.btn.refresh", locale), f"adm:u:{user_id}"),
            *back(locale),
        ]
    )
    return text, markup(*rows)


def ban_durations(user_id: int, locale: str):
    row = [
        button(t(f"adm.ban.d{code}", locale), f"adm:bd:{user_id}:{code}")
        for code in BAN_DURATIONS
    ]
    return t("adm.ban.duration", locale, id=user_id), markup(
        row[:3], row[3:], back(locale, f"u:{user_id}")
    )


def no_reason(locale: str, to: str):
    return markup([button(t("adm.btn.no_reason", locale), "adm:nr")], back(locale, to))


def confirm(text: str, token: str, locale: str, to: str = "main"):
    return text, markup(
        [
            button(t("adm.btn.confirm", locale), f"adm:ok:{token}"),
            button(t("adm.btn.cancel", locale), f"adm:{to}"),
        ]
    )


def maintenance_menu(locale: str):
    rows = [
        [
            button(
                f"{t(f'adm.mt.{mode}', locale)} · {t(f'adm.mt.d{preset}', locale)}",
                f"adm:mt:{mode}:{preset}",
            )
            for preset in presets
        ]
        for mode in flags.MAINTENANCE_MODES
        for presets in (("30", "120"), ("360", "0"))
    ]
    rows.append([button(t("adm.mt.off", locale), "adm:mt:off")])
    rows.append(back(locale))
    return t("adm.mt.ask", locale), markup(*rows)


async def features_menu(locale: str):
    rows = []
    for name in flags.FEATURES:
        mode = (await flags.feature(name))["mode"]
        rows.append(
            [
                button(
                    f"{t(f'adm.fn.{name}', locale)} · {t(f'adm.feature.{mode}', locale)}",
                    f"adm:ft:{name}",
                )
            ]
        )
    rows.append(back(locale))
    return t("adm.features.title", locale), markup(*rows)


async def feature_pick(name: str, locale: str):
    mode = (await flags.feature(name))["mode"]
    row = [
        button(t(f"adm.feature.{m}", locale), f"adm:ft:{name}:{m}")
        for m in flags.FEATURE_MODES
    ]
    return t(
        "adm.feature.pick",
        locale,
        name=t(f"adm.fn.{name}", locale),
        mode=t(f"adm.feature.{mode}", locale),
    ), markup(row, back(locale, "ft"))


async def access_menu(locale: str):
    access = await flags.access()
    row = [
        button(t(f"adm.access.{m}", locale), f"adm:ac:{m}") for m in flags.ACCESS_MODES
    ]
    return t(
        "adm.access.title",
        locale,
        mode=t(f"adm.access.{access['mode']}", locale),
        limit=access["new_per_day"] or "∞",
    ), markup(row, back(locale))


async def admins_menu(role: str, locale: str):
    rows_text = []
    kb = []
    for a in await users.admins():
        rows_text.append(
            t(
                "adm.admins.row",
                locale,
                role=t(f"adm.role.{a['role']}", locale),
                id=a["user_id"],
                username=f"@{esc(a['username'])}" if a["username"] else "",
            )
        )
        if can(role, "admins") and a["role"] != "root":
            kb.append([button(f"✖ {a['user_id']}", f"adm:ad:{a['user_id']}")])
    if can(role, "admins"):
        kb.append(
            [
                button(t("adm.btn.add_admin", locale), "adm:am:admin"),
                button(t("adm.btn.add_support", locale), "adm:am:support"),
            ]
        )
    kb.append(back(locale))
    return t("adm.admins.title", locale, rows="\n".join(rows_text)), markup(*kb)


async def audit_menu(locale: str):
    rows = [
        t(
            "adm.audit.row",
            locale,
            time=fmt_time(r["created_at"]),
            actor=r["actor_id"],
            action=esc(r["action"]),
            target=r["target_id"] or "",
        )
        for r in await users.audit_log(limit=10)
    ]
    return t(
        "adm.audit.title", locale, rows="\n".join(rows) or t("adm.audit.empty", locale)
    ), markup(back(locale))
