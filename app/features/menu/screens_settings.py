"""Экраны «Настройки»: язык, часовой пояс, префикс, уведомления архива, реклама, документы."""

from app.features.menu import keyboards as k
from app.features.menu import prefs_service as p
from app.features.menu import service
from app.features.menu.screens import Ctx, Screen
from app.platform.i18n import LANGUAGE_NAMES, t
from app.platform.telegram.buttons import button
from config import settings
from db.models.connection import get_connection_by_owner


def _onoff(value: bool) -> str:
    """Имя эмодзи состояния переключателя."""
    return "ok" if value else "cancel"


async def main(ctx: Ctx) -> Screen:
    loc = ctx.locale
    connection = await get_connection_by_owner(ctx.owner_id)
    lines = [t("menu.set.title", loc)]
    rows = [
        [
            button(LANGUAGE_NAMES[loc], "language", callback_data="m:sl"),
            button(
                await p.timezone_button_label(ctx.owner_id),
                "clock",
                callback_data="m:tz",
            ),
        ]
    ]
    if connection:
        prefix = connection["prefix"]
        rows.append(
            [
                k.btn(loc, "menu.btn.set_prefix", "m:pf", "prefix", value=prefix),
                k.btn(loc, "menu.btn.set_archive", "m:ar", "archive"),
            ]
        )
    else:
        lines.append(t("menu.set.no_conn", loc))
    rk = await service.reply_keyboard_enabled(ctx.owner_id)
    rows.append([button(t("menu.btn.set_rk", loc), _onoff(rk), callback_data="m:rk")])
    promo = not await service.promo_opt_out(ctx.owner_id)
    rows.append(
        [button(t("menu.btn.set_ads", loc), _onoff(promo), callback_data="m:ads")]
    )
    rows.append([k.btn(loc, "menu.btn.docs", "m:docs:set", "docs")])
    rows.append([k.webapp_button(loc, "menu.btn.more_settings", "app", "/settings")])
    return "\n".join(lines), k.kb(*rows, k.back(loc))


# --- документы и поддержка (задача 42б): открываются и без согласия ----------------------------


def _support_line(loc: str) -> str:
    """Контакты поддержки из env (ссылка — отдельной кнопкой, почта — текстом)."""
    if settings.SUPPORT_EMAIL:
        return t("menu.support.email", loc, email=_code(settings.SUPPORT_EMAIL))
    if settings.SUPPORT_URL:
        return t("menu.support.button", loc)
    return t("menu.support.none", loc)


def _legal_rows(loc: str) -> list[list]:
    return [
        [k.link_button(loc, "menu.btn.support", settings.SUPPORT_URL, "support")],
        [
            k.link_button(loc, "menu.btn.terms", settings.TERMS_URL, "terms"),
            k.link_button(loc, "menu.btn.privacy", settings.PRIVACY_URL, "lock"),
        ],
    ]


def docs(ctx: Ctx, back_to: str = "m:main") -> Screen:
    """`/terms`: ссылки на условия и политику, контакты поддержки."""
    loc = ctx.locale
    published = settings.TERMS_URL or settings.PRIVACY_URL
    text = t("menu.docs", loc) if published else t("menu.docs.none", loc)
    back = k.back(loc, back_to)
    return f"{text}\n\n{_support_line(loc)}", k.kb(*_legal_rows(loc), back)


def paysupport(ctx: Ctx) -> Screen:
    """`/paysupport`: как получить помощь с оплатой Stars (требование Telegram к ботам с оплатой)."""
    loc = ctx.locale
    text = f"{t('menu.paysupport', loc)}\n\n{_support_line(loc)}"
    return text, k.kb(*_legal_rows(loc), k.back(loc))


def _code(value: str) -> str:
    return f"<code>{value.replace('&', '&amp;').replace('<', '&lt;')}</code>"


def language(ctx: Ctx) -> Screen:
    rows = k.language_rows(ctx.locale, "m:sl")
    return t("menu.set.lang", ctx.locale), k.kb(*rows, k.back(ctx.locale, "m:set"))


async def timezone(ctx: Ctx) -> Screen:
    loc = ctx.locale
    current = await p.timezone_name(ctx.owner_id)
    buttons = [
        button(
            p.preset_label(name),
            f"flag_{p.TZ_FLAGS[name]}",
            "success" if name == current else None,
            callback_data=f"m:tz:{i}",
        )
        for i, name in enumerate(p.TZ_PRESETS)
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([k.btn(loc, "menu.btn.tz_manual", "m:tz:man", "edit")])
    text = t("menu.tz.title", loc)
    if current not in p.TZ_PRESETS:  # своё значение кнопкой не подсветить
        text += f"\n\n<b>{await p.timezone_label(ctx.owner_id)}</b>"
    return text, k.kb(*rows, k.back(loc, "m:set"))


def timezone_matches(locale: str, zones: list[str]) -> Screen:
    rows = [
        [button(p.preset_label(z), "clock", callback_data=f"m:tzz:{z}")] for z in zones
    ]
    rows.append([k.btn(locale, "menu.btn.cancel", "m:tz", "cancel")])
    return t("menu.tz.choose", locale), k.kb(*rows)


def timezone_input(ctx: Ctx) -> Screen:
    return t("menu.tz.input", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:tz", "cancel")]
    )


def prefix_input(ctx: Ctx) -> Screen:
    return t("menu.prefix.input", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:set", "cancel")]
    )


async def archive(ctx: Ctx) -> Screen:
    loc = ctx.locale
    prefs = await p.archive_state(ctx.owner_id)
    if prefs is None:
        return await main(ctx)
    rows = [
        [
            button(
                t(f"menu.ar.{key}", loc),
                _onoff(getattr(prefs, key)),
                callback_data=f"m:ar:{key}",
            )
        ]
        for key in p.ARCHIVE_FLAGS
    ]
    rows.append(
        [
            button(
                t(
                    "menu.ar.album_style",
                    loc,
                    value=t(f"menu.ar.style.{prefs.album_style}", loc),
                ),
                "album",
                callback_data="m:ar:album_style",
            )
        ]
    )
    rows.append([k.webapp_button(loc, "menu.btn.more_settings", "app", "/archive")])
    return t("menu.ar.title", loc), k.kb(*rows, k.back(loc, "m:set"))


async def render(screen: str, ctx: Ctx) -> Screen:
    """`set`, `set_lang`, `set_tz`, `set_tz_input`, `set_prefix`, `set_archive`, `docs`,
    `paysupport`."""
    simple = {
        "set_lang": language,
        "set_tz_input": timezone_input,
        "set_prefix": prefix_input,
        "docs": docs,
        "set_docs": lambda c: docs(c, "m:set"),
        "paysupport": paysupport,
    }
    if screen in simple:
        return simple[screen](ctx)
    asynchronous = {"set_tz": timezone, "set_archive": archive}
    return await asynchronous.get(screen, main)(ctx)
