"""«Наблюдение» в чате с ботом: `/watch`, экраны `wt:*`, добавление человека
(контакт, выбор из списка, пересланное сообщение) и ключевые слова."""

import contextlib
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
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

from app.features.gifts import prerender
from app.features.menu import keyboards as k
from app.features.menu import media
from app.features.menu import service as menu_service
from app.features.watch import (
    keywords,
    notices,
    queries,
    runner,
    screens,
    service,
    wake,
)
from app.platform.i18n import LOCALES, t
from app.platform.tasks import spawn
from app.platform.telegram.buttons import reply_button
from app.platform.utils import log_suppressed
from config import settings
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


async def _delete(message) -> None:
    try:
        await message.delete()
    except Exception:
        log_suppressed("watch/bot.py:_delete", benign=True)


async def _present(bot: Bot, message: Message, screen, *, edit: bool = True):
    text, markup = screen
    # Rich и медиа в обычный текст не превращаются: новое сообщение вместо старого
    replace = edit and any(
        getattr(message, kind, None)
        for kind in ("rich_message", "animation", "photo", "audio")
    )
    await media.present(bot, message, "watch", text, markup, edit=edit and not replace)
    if replace:
        await _delete(message)


@router.message(Command("watch"), F.chat.type == "private")
async def cmd_watch(message: Message, state: FSMContext, bot: Bot):
    user_id = message.from_user.id
    await menu_service.register(user_id)
    await state.set_state(None)
    await _drop_picker(bot, user_id, state)
    screen = await screens.hub(user_id, await get_locale(user_id))
    await _present(bot, message, screen, edit=False)


@router.message(
    Command("giftcards"),
    F.chat.type == "private",
    F.from_user.id.in_(settings.ADMIN_USER_IDS),
)
async def cmd_giftcards(message: Message, bot: Bot):
    """Отрисовать все подарки из каталога один раз: дальше они уходят по `file_id`."""
    await message.answer("Рисую подарки каталога, это займёт несколько минут.")
    spawn(prerender.catalog(bot, message.chat.id), name="gift_prerender")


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
    if action == "noop":
        await call.answer()
        return
    if action != "add":
        await _drop_picker(bot, owner_id, state)  # ушли с выбора человека

    if action in ("np", "nd", "ndy", "nk"):  # кнопки под уведомлением
        await _on_notice(call, owner_id, locale, action, numbers)
        return
    if action == "l":
        screen = await screens.people_list(owner_id, locale, numbers[0])
    elif action == "p":
        screen = await screens.card(owner_id, locale, *numbers)
    elif action == "s":
        screen = await screens.summary(owner_id, locale, *numbers)
    elif action == "e":
        await _show_entry(call, bot, owner_id, locale, *numbers)
        return
    elif action == "c":
        result = await runner.check_now(bot, owner_id, numbers[0])
        screen = await screens.card(owner_id, locale, *numbers)
        await _present(bot, call.message, screen)
        with contextlib.suppress(TelegramBadRequest):  # долгая проверка: окно закрыто
            await call.answer(t(f"watch.ui.check.{result}", locale))
        return
    elif action in ("st", "pa"):
        person = await queries.person(owner_id, numbers[0])
        if person and action == "st":
            await queries.set_stories(owner_id, numbers[0], not person["stories"])
        elif person:
            await queries.set_paused(owner_id, numbers[0], not person["paused"])
            wake.nudge()
        screen = await screens.card(owner_id, locale, *numbers)
    elif action == "del":
        screen = await screens.confirm_remove(owner_id, locale, *numbers)
    elif action == "delok":
        await queries.remove(owner_id, numbers[0])
        toast = t("watch.ui.toast.removed", locale)
        screen = await screens.people_list(owner_id, locale, numbers[1])
    elif action == "add":
        await state.set_state(WatchState.waiting_person)
        await _ask_person(bot, call.message, owner_id, state, locale, "watch.ui.add")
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


async def _show_entry(
    call, bot, owner_id, locale, user_id, back_page, page, change_id, index, cat=0
) -> None:
    """Событие из сводки: тем же видом, что уведомление, с «Назад» к той же странице."""
    try:
        found = await screens.entry(owner_id, locale, change_id, index)
    except LookupError:
        await call.answer(t("watch.ui.toast.not_saved", locale), show_alert=True)
        return
    if found is None:
        await call.answer(t("watch.ui.check.missing", locale))
        return
    await call.answer()
    who, change = found
    markup = k.kb(k.back(locale, f"wt:s:{user_id}:{back_page}:{page}:{cat}"))
    await notices.send_entry(bot, owner_id, user_id, locale, who, markup, change, index)
    await _delete(call.message)  # после отправки: иначе при сбое экран пропал бы


async def _on_notice(call, owner_id, locale, action, numbers) -> None:
    """Пауза и «не следить» прямо под уведомлением: меняются только кнопки."""
    user_id, toast = numbers[0], None
    markup = notices.notice_markup(user_id, locale)
    if action == "np":
        paused = bool(numbers[1])
        await queries.set_paused(owner_id, user_id, paused)
        wake.nudge()
        markup = notices.notice_markup(user_id, locale, paused)
        key = "watch.ui.toast.paused" if paused else "watch.ui.toast.resumed"
        toast = t(key, locale)
    elif action == "nd":  # удаление — вторым нажатием
        yes = f"wt:ndy:{user_id}"
        markup = k.kb(
            [
                k.btn(locale, "menu.btn.cancel", f"wt:nk:{user_id}", "cancel"),
                k.btn(locale, "watch.ui.btn.remove_yes", yes, "trash", "danger"),
            ]
        )
    elif action == "ndy":
        await queries.remove(owner_id, user_id)
        markup, toast = None, t("watch.ui.toast.removed", locale)
    try:
        await call.message.edit_reply_markup(reply_markup=markup)
    except Exception:
        log_suppressed("watch/bot.py:_on_notice", benign=True)
    await call.answer(toast)


async def _drop_picker(bot: Bot, chat_id: int, state: FSMContext) -> bool:
    """Удаляет вопрос «Кого добавить?»: вместе с ним клиент прячет и клавиатуру."""
    message_id = (await state.get_data()).get("picker")
    if not message_id:
        return False
    await state.update_data(picker=None)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        log_suppressed("watch/bot.py:_drop_picker", benign=True)
        return False
    return True


async def _ask_person(
    bot, message, chat_id: int, state: FSMContext, locale: str, key: str
) -> None:
    """Вопрос или отказ вместе с клавиатурой выбора; прежний вопрос заменяется."""
    await _drop_picker(bot, chat_id, state)
    sent = await message.answer(
        t(key, locale), reply_markup=picker_keyboard(locale), parse_mode="html"
    )
    await state.update_data(picker=sent.message_id)


async def _close_picker(bot: Bot, message, state: FSMContext, locale: str) -> None:
    """Убрать клавиатуру выбора, не оставляя лишних сообщений."""
    owner_id = message.from_user.id
    dropped = await _drop_picker(bot, owner_id, state)
    if await menu_service.reply_keyboard_enabled(owner_id):
        # своя клавиатура меню возвращается только вместе с сообщением
        await message.answer(
            ".", reply_markup=await _restore_keyboard(owner_id, locale)
        )
    elif not dropped:  # вопрос потерян (перезапуск): убираем клавиатуру явно
        sent = await message.answer(".", reply_markup=ReplyKeyboardRemove())
        await _delete(sent)


_USERNAME = re.compile(
    r"^\s*(?:@|(?:https?://)?t\.me/)([A-Za-z][A-Za-z0-9_]{3,31})/?\s*$"
)


def parse_username(text: str) -> str | None:
    """`@name` или ссылка `t.me/name`; приглашения и прочий текст — не username."""
    found = _USERNAME.match(text or "")
    return found.group(1) if found else None


async def _add(message: Message, state: FSMContext, bot: Bot, user_id: int):
    result = await service.add_person(bot, message.from_user.id, user_id)
    await _added(message, state, bot, result, user_id)


async def _added(message, state: FSMContext, bot: Bot, result: str, user_id):
    owner_id = message.from_user.id
    locale = await get_locale(owner_id)
    await _delete(message)  # присланный контакт или служебное «вы отправили»
    if result in ("self", "not_visible", "need_userbot", "not_found", "busy"):
        await state.set_state(WatchState.waiting_person)
        key = f"watch.ui.added.{result}"
        await _ask_person(bot, message, owner_id, state, locale, key)
        return
    await state.set_state(None)
    await _close_picker(bot, message, state, locale)
    head = t(f"watch.ui.added.{result}", locale)
    if result == "limit":
        await message.answer(head, parse_mode="html")
        return
    if result == "ok":
        await runner.check_now(bot, owner_id, user_id)  # имя и базовый снимок сразу
    text, markup = await screens.card(owner_id, locale, user_id)
    await _present(bot, message, (f"{head}\n\n{text}", markup), edit=False)


@router.message(F.users_shared.request_id == PICK_REQUEST, F.chat.type == "private")
async def on_picked(message: Message, state: FSMContext, bot: Bot):
    await _add(message, state, bot, message.users_shared.users[0].user_id)


@router.message(F.contact, F.chat.type == "private")
async def on_contact(message: Message, state: FSMContext, bot: Bot):
    if message.contact.user_id is None:  # номера нет в Telegram
        owner_id = message.from_user.id
        locale = await get_locale(owner_id)
        await state.set_state(WatchState.waiting_person)
        key = "watch.ui.added.no_account"
        await _ask_person(bot, message, owner_id, state, locale, key)
        return
    await _add(message, state, bot, message.contact.user_id)


@router.message(
    StateFilter(WatchState.waiting_person), F.forward_origin, F.chat.type == "private"
)
async def on_forwarded(message: Message, state: FSMContext, bot: Bot):
    origin = message.forward_origin
    if not isinstance(origin, MessageOriginUser) or origin.sender_user.is_bot:
        owner_id = message.from_user.id
        locale = await get_locale(owner_id)
        key = "watch.ui.added.hidden"
        await _ask_person(bot, message, owner_id, state, locale, key)
        return
    await _add(message, state, bot, origin.sender_user.id)


@router.message(F.text.in_(_CANCEL), F.chat.type == "private")
async def on_cancel_add(message: Message, state: FSMContext, bot: Bot):
    """В любом состоянии: клавиатура могла остаться на другом устройстве."""
    locale = await get_locale(message.from_user.id)
    await state.set_state(None)
    await _delete(message)
    await _close_picker(bot, message, state, locale)


@router.message(
    StateFilter(WatchState.waiting_person),
    F.text,
    ~F.text.startswith("/"),
    F.chat.type == "private",
)
async def on_add_text(message: Message, state: FSMContext, bot: Bot):
    owner_id = message.from_user.id
    if username := parse_username(message.text):
        result, user_id = await service.add_by_username(bot, owner_id, username)
        await _added(message, state, bot, result, user_id)
        return
    locale = await get_locale(owner_id)
    await _delete(message)
    await _ask_person(bot, message, owner_id, state, locale, "watch.ui.add")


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
