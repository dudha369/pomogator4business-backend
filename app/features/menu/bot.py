"""Меню в чате с ботом: `/start` (с аргументами), главное меню, статус-кнопки, подключение,
инструкции, язык и согласие. Тонкий транспорт над `service` и `screens`.

Навигация — правкой одного сообщения; шаги первого запуска (язык → согласие) показываются
вместо запрошенного экрана, запрошенный запоминается в FSM-данных (`pending`)."""

import logging

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.features.menu import screens, service, start_args
from app.features.menu.screens import Ctx
from app.features.mirror.bot import MirrorState
from app.platform.i18n import LANGUAGE_NAMES, t
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale, set_locale

logger = logging.getLogger("bot.menu")
router = Router(name="menu")

# экраны, которые показываются и до языка/согласия
_OPEN = {"lang", "consent", "declined"}


class ActivityMiddleware(BaseMiddleware):
    """last_seen в `bot_users`: не чаще раза в N минут на человека (см. service.activity).
    Сбой записи не мешает обработке события."""

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user and not user.is_bot:
            try:
                await service.activity(user.id)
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
    if screen == "userbot":
        from app.features.userbot.bot import status_view

        return await status_view(ctx.owner_id, ctx.locale)
    return await screens.render(screen, ctx)


async def _present(message: Message, text, markup, *, edit: bool) -> None:
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup, parse_mode="html")
        except TelegramBadRequest as exc:
            if "not modified" not in str(exc):
                raise
    else:
        await message.answer(text, reply_markup=markup, parse_mode="html")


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
    message: Message, user, state: FSMContext, bot: Bot, requested, *, edit: bool
) -> str:
    screen = await _resolve(user.id, state, requested)
    if screen == "mirror_add":
        await state.set_state(MirrorState.waiting_for_token)
    else:
        await state.set_state(None)  # вышли из ввода токена зеркала, если были в нём
    text, markup = await _render(screen, await _ctx(user, bot))
    await _present(message, text, markup, edit=edit)
    return screen


@router.message(CommandStart(), F.chat.type == "private")
async def cmd_start(
    message: Message, command: CommandObject, state: FSMContext, bot: Bot
):
    user = message.from_user
    arg = start_args.parse(command.args)
    await service.register(
        user.id, arg.source if arg else None, arg.raw if arg else None
    )
    if command.args:  # deep-link: стартовое сообщение не засоряет чат
        try:
            await message.delete()
        except Exception:
            log_suppressed("app/features/menu/bot.py:delete_start", benign=True)
    await state.update_data(pending=arg.screen if arg else None)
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
        "mirror": {None: "mirror", "add": "mirror_add", "cancel": "mirror"}.get(arg),
        "tut": f"tut:{arg}" if arg else "tut",
        "lang": "lang" if arg is None else None,
        "consent": "consent",
        "no": "declined",
        "agree": None,
    }.get(action, "main")

    if action == "lang" and arg in LANGUAGE_NAMES:
        await set_locale(user.id, arg)
    elif action == "agree":
        await service.accept_consent(user.id)
    elif action == "mirror" and arg == "cancel":
        await state.clear()

    screen = await _show(call.message, user, state, bot, requested, edit=True)
    toast = None
    if action == "biz" and arg == "check" and screen == "biz":
        status = await service.business_status(user.id)
        toast = t(f"menu.check.{status.state}", await get_locale(user.id))
    await call.answer(toast)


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
