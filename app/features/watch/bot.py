"""«Наблюдение» в чате с ботом: `/watch`, экраны `wt:*`, добавление человека
(контакт, выбор из списка, пересланное сообщение) и ключевые слова."""

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    KeyboardButtonRequestUsers,
    Message,
    MessageOriginUser,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from app.features.menu import media
from app.features.menu import service as menu_service
from app.features.watch import keywords, queries, runner, screens, service
from app.platform.i18n import LOCALES, t
from app.platform.telegram.buttons import reply_button
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

router = Router(name="watch")

PICK_REQUEST = 52


class WatchState(StatesGroup):
    waiting_person = State()
    waiting_word = State()


_CANCEL = {
    s["watch.ui.btn.cancel_add"]
    for s in LOCALES.values()
    if "watch.ui.btn.cancel_add" in s
}


def picker_keyboard(locale: str) -> ReplyKeyboardMarkup:
    """Выбор человека из списка умеет только reply-клавиатура."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                reply_button(
                    t("watch.ui.btn.pick", locale),
                    "user",
                    request_users=KeyboardButtonRequestUsers(
                        request_id=PICK_REQUEST, user_is_bot=False, max_quantity=1
                    ),
                )
            ],
            [reply_button(t("watch.ui.btn.cancel_add", locale), "cancel")],
        ],
        resize_keyboard=True,
    )


async def _restore_keyboard(user_id: int, locale: str):
    """Постоянная клавиатура меню, если включена, иначе убрать клавиатуру."""
    if await menu_service.reply_keyboard_enabled(user_id):
        from app.features.menu.bot import reply_keyboard  # menu.bot тяжёлый

        return reply_keyboard(locale)
    return ReplyKeyboardRemove()


async def _present(bot: Bot, message: Message, screen, *, edit: bool = True):
    text, markup = screen
    await media.present(bot, message, "watch", text, markup, edit=edit)


@router.message(Command("watch"), F.chat.type == "private")
async def cmd_watch(message: Message, state: FSMContext, bot: Bot):
    user_id = message.from_user.id
    await menu_service.register(user_id)
    await state.set_state(None)
    screen = await screens.hub(user_id, await get_locale(user_id))
    await _present(bot, message, screen, edit=False)


@router.callback_query(F.data.startswith("wt:kx:"))
async def on_mute_chat(call: CallbackQuery):
    """«Не из этого чата» под уведомлением о ключевом слове."""
    owner_id = call.from_user.id
    chat_id = int(call.data.rsplit(":", 1)[1])
    config = await queries.keywords(owner_id)
    await queries.save_keywords(
        owner_id,
        keywords.without_chat(
            config, chat_id, keywords.titles.get(chat_id, str(chat_id))
        ),
    )
    await call.answer(t("watch.chat_muted", await get_locale(owner_id)))
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        log_suppressed("watch/bot.py:on_mute_chat")


@router.callback_query(F.data.startswith("wt:"))
async def on_watch(call: CallbackQuery, state: FSMContext, bot: Bot):
    if not isinstance(call.message, Message):
        await call.answer()
        return
    owner_id = call.from_user.id
    locale = await get_locale(owner_id)
    _, action, *args = call.data.split(":")
    numbers = [int(a) for a in args]
    await state.set_state(None)
    toast = None

    if action == "open":  # из уведомления: карточка новым сообщением
        screen = await screens.card(owner_id, locale, numbers[0])
        await _present(bot, call.message, screen, edit=False)
        await call.answer()
        return
    if action == "l":
        screen = await screens.people_list(owner_id, locale, numbers[0])
    elif action == "p":
        screen = await screens.card(owner_id, locale, *numbers)
    elif action == "s":
        screen = await screens.summary(owner_id, locale, *numbers)
    elif action == "g":
        screen = await screens.gifts(owner_id, locale, *numbers)
    elif action == "c":
        await call.answer(t("watch.ui.toast.checking", locale))
        result = await runner.check_now(bot, owner_id, numbers[0])
        screen = await screens.card(owner_id, locale, *numbers)
        await _present(bot, call.message, screen)
        if result != "ok":
            await call.message.answer(t(f"watch.ui.check.{result}", locale))
        return
    elif action == "st":
        person = await queries.person(owner_id, numbers[0])
        if person:
            await queries.set_stories(owner_id, numbers[0], not person["stories"])
        screen = await screens.card(owner_id, locale, *numbers)
    elif action == "del":
        screen = await screens.confirm_remove(owner_id, locale, *numbers)
    elif action == "delok":
        await queries.remove(owner_id, numbers[0])
        toast = t("watch.ui.toast.removed", locale)
        screen = await screens.people_list(owner_id, locale, numbers[1])
    elif action == "add":
        await state.set_state(WatchState.waiting_person)
        await call.message.answer(
            t("watch.ui.add", locale),
            reply_markup=picker_keyboard(locale),
            parse_mode="html",
        )
        await call.answer()
        return
    elif action == "kw":
        screen = await screens.words(owner_id, locale, numbers[0])
    elif action == "ka":
        await state.set_state(WatchState.waiting_word)
        await call.message.answer(t("watch.ui.word_prompt", locale), parse_mode="html")
        await call.answer()
        return
    elif action in ("kd", "km"):
        config = await queries.keywords(owner_id)
        if action == "kd" and numbers[0] < len(config["words"]):
            config["words"].pop(numbers[0])
        elif action == "km":
            config["mode"] = "selected" if config["mode"] == "all" else "all"
        await queries.save_keywords(owner_id, config)
        page = numbers[1] if action == "kd" else 0
        screen = await screens.words(owner_id, locale, page)
    else:
        screen = await screens.hub(owner_id, locale)

    await _present(bot, call.message, screen)
    await call.answer(toast)


async def _add(message: Message, state: FSMContext, bot: Bot, user_id: int):
    owner_id = message.from_user.id
    locale = await get_locale(owner_id)
    result = await service.add_person(bot, owner_id, user_id)
    await state.set_state(None)
    await message.answer(
        t(f"watch.ui.added.{result}", locale),
        reply_markup=await _restore_keyboard(owner_id, locale),
        parse_mode="html",
    )
    if result not in ("ok", "exists"):
        return
    if result == "ok":
        await runner.check_now(bot, owner_id, user_id)  # имя и базовый снимок сразу
    screen = await screens.card(owner_id, locale, user_id)
    await _present(bot, message, screen, edit=False)


@router.message(F.users_shared.request_id == PICK_REQUEST, F.chat.type == "private")
async def on_picked(message: Message, state: FSMContext, bot: Bot):
    await _add(message, state, bot, message.users_shared.users[0].user_id)


@router.message(F.contact, F.chat.type == "private")
async def on_contact(message: Message, state: FSMContext, bot: Bot):
    if message.contact.user_id is None:  # номера нет в Telegram
        locale = await get_locale(message.from_user.id)
        await message.answer(t("watch.ui.added.no_account", locale), parse_mode="html")
        return
    await _add(message, state, bot, message.contact.user_id)


@router.message(
    StateFilter(WatchState.waiting_person), F.forward_origin, F.chat.type == "private"
)
async def on_forwarded(message: Message, state: FSMContext, bot: Bot):
    origin = message.forward_origin
    if not isinstance(origin, MessageOriginUser) or origin.sender_user.is_bot:
        locale = await get_locale(message.from_user.id)
        await message.answer(t("watch.ui.added.hidden", locale), parse_mode="html")
        return
    await _add(message, state, bot, origin.sender_user.id)


@router.message(
    StateFilter(WatchState.waiting_person),
    F.text,
    ~F.text.startswith("/"),
    F.chat.type == "private",
)
async def on_add_text(message: Message, state: FSMContext):
    owner_id = message.from_user.id
    locale = await get_locale(owner_id)
    if message.text not in _CANCEL:
        await message.answer(t("watch.ui.add", locale), parse_mode="html")
        return
    await state.set_state(None)
    await message.answer(
        t("watch.ui.add_cancelled", locale),
        reply_markup=await _restore_keyboard(owner_id, locale),
    )


@router.message(
    StateFilter(WatchState.waiting_word),
    F.text,
    ~F.text.startswith("/"),
    F.chat.type == "private",
)
async def on_word(message: Message, state: FSMContext, bot: Bot):
    owner_id = message.from_user.id
    locale = await get_locale(owner_id)
    config = await queries.keywords(owner_id)
    words = keywords.normalize([*config["words"], message.text])
    await queries.save_keywords(owner_id, {**config, "words": words})
    await state.set_state(None)
    screen = await screens.words(owner_id, locale)
    await _present(bot, message, screen, edit=False)
