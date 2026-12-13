"""Экраны меню: текст (HTML) и клавиатура. Подписи ≤ 1024 символов: в задаче 25 к экранам
добавится медиа, а у медиа лимит подписи именно такой (проверяет тест)."""

import html
import logging
from dataclasses import dataclass

from aiogram.types import InlineKeyboardMarkup

from app.features.admin import test_state
from app.features.menu import keyboards as k
from app.features.menu import service
from app.features.menu.service import State
from app.features.menu.start_args import TOPICS
from app.platform.emoji import E
from app.platform.i18n import LANGUAGE_NAMES, t
from app.platform.telegram.buttons import button
from config import settings
from db.models.user_locale import has_chosen_locale

Screen = tuple[str, InlineKeyboardMarkup]

logger = logging.getLogger("bot.menu")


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


async def _test_banner(ctx: Ctx) -> str:
    """Плашка режима тестирования администратора (подмена тарифа, имитация состояний)."""
    snap = await test_state.snapshot(ctx.owner_id)
    what = []
    if snap["plan"]:
        what.append(t("menu.test.what.plan", ctx.locale, plan=snap["plan"]))
    if snap["sim"]:
        what.append(t("menu.test.what.sim", ctx.locale))
    return t("menu.test.banner", ctx.locale, what=", ".join(what)) if what else ""


async def _announcement(ctx: Ctx) -> str:
    """Объявление-баннер (задача 31) строкой над главным меню; подпись экрана ≤ 1024."""
    from app.features.broadcast import announce  # лениво: broadcast импортирует admin

    try:
        note = await announce.current(ctx.locale)
    except Exception:
        logger.exception("Не удалось прочитать объявление")
        return ""
    if not note:
        return ""
    text = note["text"]
    text = text if len(text) <= 220 else text[:219] + "…"
    return f"{E.ads.html} {html.escape(text)}"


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
    if banner := await _test_banner(ctx):
        text = f"{banner}\n\n{text}"
    if note := await _announcement(ctx):
        text = f"{note}\n\n{text}"
    row_services = [k.status_button(loc, "mirror", st.mirror.state, "m:mirror")]
    if st.userbot:
        row_services.append(k.status_button(loc, "userbot", st.userbot.state, "m:ub"))
    return text, k.kb(
        [k.status_button(loc, "biz", st.business.state, "m:biz")],
        row_services,
        [
            k.btn(loc, "menu.btn.functions", "m:fn", "functions"),
            k.btn(loc, "menu.btn.plan", "m:plan", "plan"),
        ],
        [
            k.btn(loc, "menu.btn.settings", "m:set", "settings"),
            k.btn(loc, "menu.btn.guide", "m:tut", "guide"),
        ],
        # длинные подписи в пару не влезают: по одной и в самом конце
        [k.webapp_button(loc, "menu.btn.archive", "archive", "/archive")],
        [k.webapp_button(loc, "menu.btn.app", "app")],
    )


def _row(*buttons):
    return [b for b in buttons if b]


async def business(ctx: Ctx) -> Screen:
    loc = ctx.locale
    st = await service.business_status(ctx.owner_id)
    check = [k.btn(loc, "menu.btn.check", "m:biz:check", "refresh")]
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


# тема инструкции → имя эмодзи в реестре
_TOPIC_ICON = {
    "business": "bot",
    "userbot": "userbot",
    "mirror": "mirror",
    "archive": "archive",
}


async def tutorials(ctx: Ctx) -> Screen:
    loc = ctx.locale
    rows = [
        [k.btn(loc, f"menu.tut.btn.{topic}", f"m:tut:{topic}", _TOPIC_ICON[topic])]
        for topic in TOPICS
    ]
    return t("menu.tut.list", loc), k.kb(*rows, k.back(loc))


def tutorial(ctx: Ctx, topic: str) -> Screen:
    return t(f"menu.tut.{topic}", ctx.locale), k.kb(k.back(ctx.locale, "m:tut"))


async def language(ctx: Ctx) -> Screen:
    rows = [
        [button(name, "language", callback_data=f"m:lang:{code}")]
        for code, name in LANGUAGE_NAMES.items()
    ]
    if await has_chosen_locale(ctx.owner_id):
        rows.append(k.back(ctx.locale))
    return t("menu.lang.title", ctx.locale), k.kb(*rows)


def consent(ctx: Ctx) -> Screen:
    loc = ctx.locale
    return t("menu.consent", loc), k.kb(
        _row(
            k.link_button(loc, "menu.btn.terms", settings.TERMS_URL, "terms"),
            k.link_button(loc, "menu.btn.privacy", settings.PRIVACY_URL, "lock"),
        ),
        [k.btn(loc, "menu.btn.agree", "m:agree", "ok", "success")],
        [k.btn(loc, "menu.btn.decline", "m:no", "cancel", "danger")],
    )


def mirror_add(ctx: Ctx) -> Screen:
    """Шаг ввода токена (текст тот же, что у /mirror); состояние FSM ставит транспорт."""
    return t("mirror.onboarding", ctx.locale), k.kb(
        [k.btn(ctx.locale, "menu.btn.cancel", "m:mirror:cancel", "cancel")]
    )


def declined(ctx: Ctx) -> Screen:
    loc = ctx.locale
    return t("menu.consent.declined", loc), k.kb(
        [k.btn(loc, "menu.btn.back_to_consent", "m:consent", "back")]
    )


async def render(screen: str, ctx: Ctx) -> Screen:
    """Экран по имени: main, biz, mirror, mirror_add, mirror_off, userbot, plan, tut, tut:<тема>, lang, consent, declined,
    docs, paysupport, fn/fg:<группа>/fm:<модуль> (Функционал), set* (Настройки)."""
    if screen.startswith("tut:") and screen[4:] in TOPICS:
        return tutorial(ctx, screen[4:])
    if screen.split(":")[0] in ("fn", "fg", "fm"):
        from app.features.menu import screens_commands

        return await screens_commands.render(screen, ctx)
    if screen.startswith("set") or screen in ("docs", "paysupport"):
        from app.features.menu import screens_settings

        return await screens_settings.render(screen, ctx)
    simple = {"consent": consent, "declined": declined, "mirror_add": mirror_add}
    if screen in simple:
        return simple[screen](ctx)
    if screen in ("mirror", "mirror_off", "userbot", "plan"):
        from app.features.menu import screens_services

        return await getattr(screens_services, screen)(ctx)
    asynchronous = {"main": main, "biz": business, "tut": tutorials, "lang": language}
    return await asynchronous.get(screen, main)(ctx)
