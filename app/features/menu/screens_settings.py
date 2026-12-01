"""Экраны «Настройки»: язык, часовой пояс, префикс, уведомления архива."""

from aiogram.types import InlineKeyboardButton

from app.features.menu import keyboards as k
from app.features.menu import prefs_service as p
from app.features.menu import service
from app.features.menu.screens import Ctx, Screen
from app.platform.i18n import LANGUAGE_NAMES, t
from db.models.connection import get_connection_by_owner


def _onoff(value: bool) -> str:
    return "✅" if value else "⛔"


async def main(ctx: Ctx) -> Screen:
    loc = ctx.locale
    connection = await get_connection_by_owner(ctx.owner_id)
    lines = [
        t("menu.set.title", loc),
        t("menu.set.line.lang", loc, value=LANGUAGE_NAMES[loc]),
        t("menu.set.line.tz", loc, value=await p.timezone_label(ctx.owner_id)),
    ]
    rows = [
        [k.btn(loc, "menu.btn.set_lang", "m:sl"), k.btn(loc, "menu.btn.set_tz", "m:tz")]
    ]
    if connection:
        prefs = await p.archive_state(ctx.owner_id)
        lines.append(t("menu.set.line.prefix", loc, value=_code(connection["prefix"])))
        lines.append(
            t(
                "menu.set.line.archive",
                loc,
                rich=_onoff(prefs.rich),
                edits=_onoff(prefs.edit_history),
            )
        )
        rows.append(
            [
                k.btn(loc, "menu.btn.set_prefix", "m:pf"),
                k.btn(loc, "menu.btn.set_archive", "m:ar"),
            ]
        )
    else:
        lines.append(t("menu.set.no_conn", loc))
    rk = await service.reply_keyboard_enabled(ctx.owner_id)
    rows.append(
        [
            InlineKeyboardButton(
                text=f"{_onoff(rk)} {t('menu.btn.set_rk', loc)}", callback_data="m:rk"
            )
        ]
    )
    rows.append([k.webapp_button(loc, "menu.btn.more_settings", "/settings")])
    return "\n".join(lines), k.kb(*rows, k.back(loc))


def _code(value: str) -> str:
    return f"<code>{value.replace('&', '&amp;').replace('<', '&lt;')}</code>"


def language(ctx: Ctx) -> Screen:
    rows = [
        [InlineKeyboardButton(text=name, callback_data=f"m:sl:{code}")]
        for code, name in LANGUAGE_NAMES.items()
    ]
    return t("menu.lang.title", ctx.locale), k.kb(*rows, k.back(ctx.locale, "m:set"))


async def timezone(ctx: Ctx) -> Screen:
    loc = ctx.locale
    buttons = [
        InlineKeyboardButton(text=p.preset_label(name), callback_data=f"m:tz:{i}")
        for i, name in enumerate(p.TZ_PRESETS)
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([k.btn(loc, "menu.btn.tz_manual", "m:tz:man")])
    text = t("menu.tz.title", loc, value=await p.timezone_label(ctx.owner_id))
    return text, k.kb(*rows, k.back(loc, "m:set"))


def timezone_input(ctx: Ctx) -> Screen:
    return t("menu.tz.input", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:tz")]
    )


def prefix_input(ctx: Ctx) -> Screen:
    return t("menu.prefix.input", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:set")]
    )


async def archive(ctx: Ctx) -> Screen:
    loc = ctx.locale
    prefs = await p.archive_state(ctx.owner_id)
    if prefs is None:
        return await main(ctx)
    rows = [
        [
            InlineKeyboardButton(
                text=f"{_onoff(getattr(prefs, key))} {t(f'menu.ar.{key}', loc)}",
                callback_data=f"m:ar:{key}",
            )
        ]
        for key in p.ARCHIVE_FLAGS
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text=t(
                    "menu.ar.album_style",
                    loc,
                    value=t(f"menu.ar.style.{prefs.album_style}", loc),
                ),
                callback_data="m:ar:album_style",
            )
        ]
    )
    rows.append([k.webapp_button(loc, "menu.btn.more_settings", "/archive")])
    return t("menu.ar.title", loc), k.kb(*rows, k.back(loc, "m:set"))


async def render(screen: str, ctx: Ctx) -> Screen:
    """`set`, `set_lang`, `set_tz`, `set_tz_input`, `set_prefix`, `set_archive`."""
    simple = {
        "set_lang": language,
        "set_tz_input": timezone_input,
        "set_prefix": prefix_input,
    }
    if screen in simple:
        return simple[screen](ctx)
    asynchronous = {"set_tz": timezone, "set_archive": archive}
    return await asynchronous.get(screen, main)(ctx)
