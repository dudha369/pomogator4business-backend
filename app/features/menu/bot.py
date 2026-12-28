"""Меню в чате с ботом: `/start` (с аргументами), главное меню, статус-кнопки, подключение,
инструкции, язык, согласие, документы (`/terms`) и помощь с оплатой (`/paysupport`). Тонкий транспорт над `service` и `screens`.

Навигация — правкой одного сообщения; шаги первого запуска (язык → согласие) показываются
вместо запрошенного экрана, запрошенный запоминается в FSM-данных (`pending`)."""

import logging

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from app.features.connection import marks
from app.features.menu import (
    catalog,
    media,
    screens,
    screens_aliases,
    screens_settings,
    service,
    start_args,
)
from app.features.menu import prefs_service as prefs
from app.features.menu.screens import Ctx
from app.features.mirror.bot import MirrorState
from app.features.mirror.setup import disconnect_mirror
from app.platform.i18n import LANGUAGE_NAMES, LOCALES, t
from app.platform.telegram import aliases
from app.platform.telegram.buttons import reply_button
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale, set_locale

logger = logging.getLogger("bot.menu")
router = Router(name="menu")


class SettingsState(StatesGroup):
    """Ожидание текста: новый префикс или часовой пояс."""

    waiting_prefix = State()
    waiting_tz = State()
    waiting_alias = State()


_INPUT_STATES = {
    "set_prefix": SettingsState.waiting_prefix,
    "set_tz_input": SettingsState.waiting_tz,
}

# экраны, которые показываются и до языка/согласия
_OPEN = {"lang", "consent", "declined", "docs", "paysupport"}


class ActivityMiddleware(BaseMiddleware):
    """last_seen в `bot_users`: не чаще раза в N минут на человека (см. service.activity).
    Сбой записи не мешает обработке события."""

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user and not user.is_bot:
            try:
                await service.activity(
                    user.id, user.username, user.full_name, profile=True
                )
            except Exception:
                logger.exception("Не удалось обновить last_seen")
        return await handler(event, data)


router.message.outer_middleware(ActivityMiddleware())
router.callback_query.outer_middleware(ActivityMiddleware())


async def _ctx(user, bot: Bot) -> Ctx:
    return Ctx(
        owner_id=user.id,
        locale=await get_locale(user.id),
        username=(await bot.me()).username or "",
        first_name=user.first_name or user.full_name,
    )


async def _render(screen: str, ctx: Ctx):
    return await screens.render(screen, ctx)


async def _take_pending(state: FSMContext) -> str | None:
    pending = (await state.get_data()).get("pending")
    if pending:
        await state.update_data(pending=None)
    return pending


async def _resolve(user_id: int, state: FSMContext, requested: str | None) -> str:
    """Какой экран показать: шаг первого запуска, запрошенный или запомненный."""
    step = await service.next_step(user_id)
    if step and requested not in _OPEN:
        if requested:
            await state.update_data(pending=requested)
        return step
    return requested or await _take_pending(state) or "main"


async def _show(
    message: Message,
    user,
    state: FSMContext,
    bot: Bot,
    requested,
    *,
    edit: bool,
) -> tuple[str, int | None]:
    """(показанный экран, id сообщения с ним)."""
    screen = await _resolve(user.id, state, requested)
    if screen in (
        "main",
        "biz",
    ):  # статус «подключён» сверяется с Telegram, не с таблицей
        await service.refresh_business(bot, user.id)
    if screen == "mirror_add":
        await state.set_state(MirrorState.waiting_for_token)
    elif screen in _INPUT_STATES:
        await state.set_state(_INPUT_STATES[screen])
    elif screen.startswith("aa:"):
        await state.set_state(SettingsState.waiting_alias)
        await state.update_data(alias_command=screen[3:])
    else:
        await state.set_state(None)  # вышли из ввода токена зеркала, если были в нём
    text, markup = await _render(screen, await _ctx(user, bot))
    if edit:
        marks.forget(user.id, getattr(message, "message_id", None))
    shown = await media.present(bot, message, screen, text, markup, edit=edit)
    message_id = getattr(shown, "message_id", None)
    await _mark_guide(bot, user.id, screen, message_id)
    return screen, message_id


async def _mark_guide(bot, user_id: int, screen: str, message_id: int | None):
    """Инструкция подключения исчезнет, когда бот подключится."""
    if not message_id or screen not in ("biz", "tut:business"):
        return
    status = await service.business_status(user_id)
    if status.state is not service.State.ok:
        marks.remember(user_id, getattr(bot, "id", None), "guide", message_id)


async def start_flow(message: Message, user, state: FSMContext, bot: Bot) -> None:
    """Первый экран как после `/start` (режим тестирования администратора: повторный
    онбординг). Новое сообщение, без аргумента."""
    await state.update_data(pending=None)
    await _show(message, user, state, bot, None, edit=False)


async def _drop_reply_keyboard(message: Message) -> None:
    """Клиент держит клавиатуру, пока её не уберут сообщением (например, после смены
    базы настройка уже «выключена», а кнопки внизу остались). Сбой не мешает `/start`."""
    _rk_carriers.pop(message.chat.id, None)
    try:
        sent = await message.answer(
            ".", reply_markup=ReplyKeyboardRemove(), disable_notification=True
        )
        await message.bot.delete_message(
            chat_id=message.chat.id, message_id=sent.message_id
        )
    except Exception:
        log_suppressed("app/features/menu/bot.py:drop_keyboard", benign=True)


@router.message(CommandStart(), F.chat.type == "private")
async def cmd_start(
    message: Message, command: CommandObject, state: FSMContext, bot: Bot
):
    user = message.from_user
    arg = start_args.parse(command.args)
    created = await service.register(
        user.id, arg.source if arg else None, arg.raw if arg else None
    )
    from app.features.billing.start import (
        on_start_arg,  # лениво: меньше связей при импорте
    )

    await on_start_arg(message, command.args, created)
    if command.args:  # deep-link: стартовое сообщение не засоряет чат
        try:
            await message.delete()
        except Exception:
            log_suppressed("app/features/menu/bot.py:delete_start", benign=True)
    await state.update_data(pending=arg.screen if arg else None)
    if not await service.reply_keyboard_enabled(user.id):
        await _drop_reply_keyboard(message)
    await _show(message, user, state, bot, None, edit=False)


@router.callback_query(F.data.startswith("m:"))
async def on_menu(call: CallbackQuery, state: FSMContext, bot: Bot):
    if not isinstance(call.message, Message):
        await call.answer()
        return
    _, action, *rest = call.data.split(":")
    arg = rest[0] if rest else None
    user = call.from_user

    requested = {
        "main": "main",
        "biz": "biz",
        "mirror": {
            None: "mirror",
            "add": "mirror_add",
            "cancel": "mirror",
            "off": "mirror_off",
            "yes": "mirror",
            "check": "mirror",
        }.get(arg),
        "ub": "userbot",
        "plan": "plan",
        "rk": "set",
        "tut": f"tut:{arg}" if arg else "tut",
        "lang": "lang" if arg is None else None,
        "consent": "consent",
        "no": "declined",
        "agree": None,
        "fn": "fn",
        "fg": f"fg:{arg}",
        "fm": f"fm:{arg}",
        "ft": f"fm:{arg}",
        "set": "set",
        "al": f"al:{arg}",
        "alc": f"alc:{arg}",
        "aa": f"aa:{arg}",
        "ax": f"alc:{arg}",
        "sl": "set_lang" if arg is None else "set",
        "tz": {None: "set_tz", "man": "set_tz_input"}.get(arg, "set"),
        "tzz": "set",
        "pf": "set_prefix",
        "ar": "set_archive",
        "ads": "set",
        "docs": "set_docs" if arg == "set" else "docs",
        "paysupport": "paysupport",
    }.get(action, "main")

    toast = None
    if action in ("lang", "sl") and arg in LANGUAGE_NAMES:
        await set_locale(user.id, arg)
    elif action == "agree":
        await service.accept_consent(user.id)
    elif action == "mirror" and arg == "cancel":
        await state.clear()
    elif action == "mirror" and arg == "yes":
        await disconnect_mirror(user.id)
        toast = t("menu.mirror.toast.off", await get_locale(user.id))
    elif action == "rk":
        toast = await _toggle_reply_keyboard(call.message, user.id)
    elif action == "ax" and len(rest) == 2:
        key = await screens_aliases.toggle(user.id, rest[0], rest[1])
        toast = t(key, await get_locale(user.id))
    elif action == "ft" and arg:
        toast = await _toggle_module(user.id, arg)
    elif action == "tz" and arg and arg.isdigit():
        await prefs.save_preset(user.id, int(arg))
    elif action == "tzz" and arg:
        await prefs.save_zone(user.id, arg)
    elif action == "ar" and arg:
        await prefs.toggle_archive(user.id, arg)
    elif action == "ads":
        opted_out = await service.set_promo_opt_out(
            user.id, not await service.promo_opt_out(user.id)
        )
        toast = t(
            "menu.ads.toast.off" if opted_out else "menu.ads.toast.on",
            await get_locale(user.id),
        )

    # «Тариф» из предупреждения: экран приходит новым сообщением, предупреждение остаётся
    edit = not (action == "plan" and arg == "new")
    screen, _ = await _show(call.message, user, state, bot, requested, edit=edit)
    if action == "mirror" and arg == "check" and screen == "mirror":
        status = await service.mirror_status(user.id)
        toast = t(f"menu.mirror.check.{status.state}", await get_locale(user.id))
    await call.answer(toast)


async def _toggle_module(user_id: int, module: str) -> str:
    """Переключает модуль; текст всплывающей подсказки."""
    locale = await get_locale(user_id)
    result = await catalog.toggle(user_id, module)
    if result is None:
        return t("menu.fn.toast.denied", locale)
    return t("menu.fn.toast.on" if result else "menu.fn.toast.off", locale)


_RK_SCREENS = {
    "menu.rk.menu": "main",
    "menu.rk.plan": "plan",
    "menu.rk.fn": "fn",
    "menu.rk.set": "set",
}
_RK_ICONS = {"main": "home", "fn": "functions", "plan": "plan", "set": "settings"}
# тексты кнопок на всех языках: нажатие приходит обычным сообщением
_RK_TEXTS = {
    strings[key]: screen
    for key, screen in _RK_SCREENS.items()
    for strings in LOCALES.values()
    if key in strings
}


def reply_keyboard(locale: str) -> ReplyKeyboardMarkup:
    """Постоянная клавиатура внизу чата (необязательная настройка)."""
    row = [
        reply_button(t(key, locale), _RK_ICONS[screen])
        for key, screen in _RK_SCREENS.items()
    ]
    return ReplyKeyboardMarkup(
        keyboard=[row[:2], row[2:]], resize_keyboard=True, is_persistent=True
    )


# чат → сообщение, на котором держится клавиатура. Только в памяти: после перезапуска
# в чате может остаться лишняя точка, миграция ради этого не нужна
_rk_carriers: dict[int, int] = {}


async def _toggle_reply_keyboard(message: Message, user_id: int) -> str:
    """Включает или убирает клавиатуру; возвращает текст всплывающей подсказки.

    Клавиатура меняется только вместе с сообщением. Включающее остаётся в чате (без
    него клиент прячет клавиатуру), убирающее и прежнее включающее удаляются."""
    locale = await get_locale(user_id)
    enabled = await service.toggle_reply_keyboard(user_id)
    carrier = await message.answer(
        ".",
        reply_markup=reply_keyboard(locale) if enabled else ReplyKeyboardRemove(),
        disable_notification=True,
    )
    obsolete = [_rk_carriers.pop(message.chat.id, None)]
    if enabled:
        _rk_carriers[message.chat.id] = carrier.message_id
    else:
        obsolete.append(carrier.message_id)
    for message_id in filter(None, obsolete):
        try:
            await message.bot.delete_message(
                chat_id=message.chat.id, message_id=message_id
            )
        except Exception:
            log_suppressed("app/features/menu/bot.py:delete_keyboard", benign=True)
    return t("menu.rk.on" if enabled else "menu.rk.off", locale)


# чат → последнее меню, открытое с reply-клавиатуры (в памяти, как и `_rk_carriers`)
_rk_menus: dict[int, int] = {}


async def _delete_quietly(message: Message, message_id: int) -> None:
    try:
        await message.bot.delete_message(chat_id=message.chat.id, message_id=message_id)
    except Exception:
        log_suppressed("app/features/menu/bot.py:delete_reply_menu", benign=True)


# без фильтра состояния: кнопка клавиатуры выходит из ввода префикса, пояса, токена
@router.message(F.text.in_(_RK_TEXTS), F.chat.type == "private")
async def on_reply_button(message: Message, state: FSMContext, bot: Bot):
    """Нажатие приходит обычным сообщением: убираем его и прошлое меню."""
    await _delete_quietly(message, message.message_id)
    await service.register(message.from_user.id)
    _, shown = await _show(
        message, message.from_user, state, bot, _RK_TEXTS[message.text], edit=False
    )
    old = _rk_menus.pop(message.chat.id, None)
    if shown:
        _rk_menus[message.chat.id] = shown
        if old and old != shown:
            await _delete_quietly(message, old)


@router.message(Command("settings"), F.chat.type == "private")
async def cmd_settings(message: Message, state: FSMContext, bot: Bot):
    user = message.from_user
    await service.register(user.id)
    await _show(message, user, state, bot, "set", edit=False)


@router.message(Command("language"), F.chat.type == "private")
async def cmd_language(message: Message, state: FSMContext, bot: Bot):
    user = message.from_user
    await service.register(user.id)
    await _show(message, user, state, bot, "set_lang", edit=False)


@router.message(Command("terms"), F.chat.type == "private")
async def cmd_terms(message: Message, state: FSMContext, bot: Bot):
    """Условия, политика и поддержка; работает и без согласия."""
    await service.register(message.from_user.id)
    await _show(message, message.from_user, state, bot, "docs", edit=False)


@router.message(Command("paysupport"), F.chat.type == "private")
async def cmd_paysupport(message: Message, state: FSMContext, bot: Bot):
    """Помощь с оплатой Stars (Telegram требует её от ботов с платежами)."""
    await service.register(message.from_user.id)
    await _show(message, message.from_user, state, bot, "paysupport", edit=False)


@router.message(
    SettingsState.waiting_prefix,
    F.text,
    ~F.text.startswith("/"),
    F.chat.type == "private",
)
async def on_new_prefix(message: Message, state: FSMContext, bot: Bot):
    locale = await get_locale(message.from_user.id)
    if not await prefs.save_prefix(message.from_user.id, message.text.strip()):
        await message.answer(t("menu.prefix.invalid", locale), parse_mode="html")
        return
    await _show(message, message.from_user, state, bot, "set", edit=False)


@router.message(
    SettingsState.waiting_tz, F.text, ~F.text.startswith("/"), F.chat.type == "private"
)
async def on_new_timezone(message: Message, state: FSMContext, bot: Bot):
    locale = await get_locale(message.from_user.id)
    if not await prefs.save_timezone(message.from_user.id, message.text):
        zones = prefs.search_zones(message.text)
        if len(zones) > 1:
            text, markup = screens_settings.timezone_matches(locale, zones)
            await message.answer(text, reply_markup=markup, parse_mode="html")
            return
        if not zones or not await prefs.save_zone(message.from_user.id, zones[0]):
            await message.answer(t("menu.tz.invalid", locale), parse_mode="html")
            return
    await _show(message, message.from_user, state, bot, "set", edit=False)


@router.message(
    SettingsState.waiting_alias,
    F.text,
    ~F.text.startswith("/"),
    F.chat.type == "private",
)
async def on_new_alias(message: Message, state: FSMContext, bot: Bot):
    user = message.from_user
    name = (await state.get_data()).get("alias_command", "")
    prefix = await screens_aliases.prefix_of(user.id)
    error = await aliases.add(user.id, name, message.text, prefix)
    if error:
        locale = await get_locale(user.id)
        await message.answer(t(f"menu.al.error.{error}", locale))
        return
    await _show(message, user, state, bot, f"alc:{name}", edit=False)


async def prompt_consent(bot: Bot, user_id: int, chat_id: int) -> bool:
    """Подключение бота мимо `/start`: заносим человека в реестр и просим согласие.
    True — сообщение отправлено."""
    await service.register(user_id)
    if not await service.needs_consent(user_id):
        return False
    ctx = Ctx(owner_id=user_id, locale=await get_locale(user_id), username="")
    text, markup = screens.consent(ctx)
    await bot.send_message(
        chat_id=chat_id, text=text, reply_markup=markup, parse_mode="html"
    )
    return True
