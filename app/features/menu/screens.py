"""Экраны меню: текст (HTML) и клавиатура. Подписи ≤ 1024 символов: в задаче 25 к экранам
добавится медиа, а у медиа лимит подписи именно такой (проверяет тест)."""

import html
from dataclasses import dataclass

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.features.menu import keyboards as k
from app.features.menu import service
from app.features.menu.service import State
from app.features.menu.start_args import TOPICS
from app.platform.i18n import LANGUAGE_NAMES, t
from config import settings
from db.models.user_locale import has_chosen_locale

Screen = tuple[str, InlineKeyboardMarkup]


@dataclass(frozen=True)
class Ctx:
    owner_id: int
    locale: str
    username: str  # имя этого бота, для инструкции подключения
    first_name: str = ""


def _legal(ctx: Ctx) -> str:
    if not (settings.TERMS_URL and settings.PRIVACY_URL):
        return ""
    return t(
        "menu.main.legal",
        ctx.locale,
        terms=html.escape(settings.TERMS_URL, quote=True),
        privacy=html.escape(settings.PRIVACY_URL, quote=True),
    )


async def main(ctx: Ctx) -> Screen:
    st = await service.statuses(ctx.owner_id)
    part = await service.greeting_part(ctx.owner_id)
    text = t(
        "menu.main",
        ctx.locale,
        greeting=t(f"menu.greet.{part}", ctx.locale),
        name=html.escape(ctx.first_name),
        legal=_legal(ctx),
    )
    loc = ctx.locale
    row_services = [k.status_button(loc, "mirror", st.mirror.state, "m:mirror")]
    if st.userbot:
        row_services.append(
            k.status_button(loc, "userbot", st.userbot.state, "ub:menu")
        )
    return text, k.kb(
        [k.status_button(loc, "biz", st.business.state, "m:biz")],
        [
            k.webapp_button(loc, "menu.btn.archive", "/archive"),
            k.webapp_button(loc, "menu.btn.app"),
        ],
        row_services,
        [
            k.btn(loc, "menu.btn.functions", "m:fn"),
            k.btn(loc, "menu.btn.settings", "m:set"),
        ],
        [k.btn(loc, "menu.btn.guide", "m:tut")],
    )


def _row(*buttons):
    return [b for b in buttons if b]


async def business(ctx: Ctx) -> Screen:
    loc = ctx.locale
    st = await service.business_status(ctx.owner_id)
    check = [k.btn(loc, "menu.btn.check", "m:biz:check")]
    if st.state is State.ok:
        text = t("menu.biz.ok", loc)
        if st.optional:
            notes = "\n".join(
                f"• {t(f'menu.right.note.{r}', loc)}" for r in st.optional
            )
            text += t("menu.biz.optional", loc, notes=notes)
        return text, k.kb(check, k.back(loc))
    if st.missing:
        missing = ", ".join(t(f"menu.right.{name}", loc) for name in st.missing)
        return t("menu.biz.rights", loc, missing=missing), k.kb(check, k.back(loc))
    head = t("menu.biz.disabled" if st.disabled else "menu.biz.off", loc)
    text = head + t("menu.biz.steps", loc, username=ctx.username)
    return text, k.kb([k.copy_button(loc, ctx.username)], check, k.back(loc))


async def mirror(ctx: Ctx) -> Screen:
    from app.features.limits import plans
    from app.features.limits import service as limits
    from app.features.mirror.queries import get_mirror

    loc = ctx.locale
    st = await service.mirror_status(ctx.owner_id)
    row = await get_mirror(ctx.owner_id)
    text = t("menu.mirror.info", loc)
    limit = plans.limit_for((await limits.plan_of(ctx.owner_id))["plan"], "mirrors")
    if limit is not None:
        used = 1 if st.state is not State.off else 0
        text += t("menu.mirror.limit", loc, used=used, limit=limit)
    if st.state is not State.off:
        name = html.escape(
            (row or {}).get("bot_username") or t("menu.mirror.name_unknown", loc)
        )
        text += t(f"menu.mirror.{st.state}", loc, username=name)
    rows = (
        [[k.btn(loc, "menu.btn.mirror_add", "m:mirror:add")]]
        if st.state is State.off
        else []
    )
    return text, k.kb(*rows, k.back(loc))


async def tutorials(ctx: Ctx) -> Screen:
    loc = ctx.locale
    rows = [[k.btn(loc, f"menu.tut.btn.{topic}", f"m:tut:{topic}")] for topic in TOPICS]
    return t("menu.tut.list", loc), k.kb(*rows, k.back(loc))


def tutorial(ctx: Ctx, topic: str) -> Screen:
    return t(f"menu.tut.{topic}", ctx.locale), k.kb(k.back(ctx.locale, "m:tut"))


async def language(ctx: Ctx) -> Screen:
    rows = [
        [InlineKeyboardButton(text=name, callback_data=f"m:lang:{code}")]
        for code, name in LANGUAGE_NAMES.items()
    ]
    if await has_chosen_locale(ctx.owner_id):
        rows.append(k.back(ctx.locale))
    return t("menu.lang.title", ctx.locale), k.kb(*rows)


def consent(ctx: Ctx) -> Screen:
    loc = ctx.locale
    return t("menu.consent", loc), k.kb(
        _row(
            k.link_button(loc, "menu.btn.terms", settings.TERMS_URL),
            k.link_button(loc, "menu.btn.privacy", settings.PRIVACY_URL),
        ),
        [k.btn(loc, "menu.btn.agree", "m:agree")],
        [k.btn(loc, "menu.btn.decline", "m:no")],
    )


def mirror_add(ctx: Ctx) -> Screen:
    """Шаг ввода токена (текст тот же, что у /mirror); состояние FSM ставит транспорт."""
    return t("mirror.onboarding", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:mirror:cancel")]
    )


def declined(ctx: Ctx) -> Screen:
    loc = ctx.locale
    return t("menu.consent.declined", loc), k.kb(
        [k.btn(loc, "menu.btn.back_to_consent", "m:consent")]
    )


async def render(screen: str, ctx: Ctx) -> Screen:
    """Экран по имени: main, biz, mirror, mirror_add, tut, tut:<тема>, lang, consent, declined,
    fn/fg:<группа>/fm:<модуль> (Функционал), set* (Настройки)."""
    if screen.startswith("tut:") and screen[4:] in TOPICS:
        return tutorial(ctx, screen[4:])
    if screen.split(":")[0] in ("fn", "fg", "fm"):
        from app.features.menu import screens_commands

        return await screens_commands.render(screen, ctx)
    if screen.startswith("set"):
        from app.features.menu import screens_settings

        return await screens_settings.render(screen, ctx)
    simple = {"consent": consent, "declined": declined, "mirror_add": mirror_add}
    if screen in simple:
        return simple[screen](ctx)
    asynchronous = {
        "main": main,
        "biz": business,
        "mirror": mirror,
        "tut": tutorials,
        "lang": language,
    }
    return await asynchronous.get(screen, main)(ctx)
