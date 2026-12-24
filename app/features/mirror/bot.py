from aiogram import Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, Message

from app.features.mirror.queries import get_mirror
from app.features.mirror.setup import (
    MirrorSetupError,
    connect_mirror,
    disconnect_mirror,
)
from app.platform.i18n import t
from app.platform.telegram.buttons import BOTFATHER_URL, button
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

router = Router(name="mirror_setup")


_ERROR_KEYS = {
    "invalid_format": "mirror.invalid_token_format",
    "connection_failed": "mirror.connection_failed",
    "start_failed": "mirror.start_failed",
    "limit_reached": "mirror.limit_reached",
    "feature_disabled": "mirror.feature_off",
}


async def _erase_token_message(message: Message) -> None:
    """Токен — секрет: не оставляем его в истории чата."""
    try:
        await message.delete()
    except Exception:
        log_suppressed("app/features/mirror/bot.py:erase_token", benign=True)


async def _answer(message: Message, locale: str, key: str, *rows, **kwargs) -> None:
    markup = InlineKeyboardMarkup(inline_keyboard=list(rows)) if rows else None
    await message.answer(
        t(key, locale, **kwargs), parse_mode="html", reply_markup=markup
    )


class MirrorState(StatesGroup):
    waiting_for_token = State()


@router.message(Command("mirror"))
async def cmd_mirror(message: Message, state: FSMContext):
    locale = await get_locale(message.from_user.id)
    existing = await get_mirror(message.from_user.id)
    if existing and existing["is_active"]:
        name = existing["bot_username"]
        await _answer(message, locale, "mirror.already_connected", username=name)
        return

    botfather = button(t("menu.btn.botfather", locale), "bot", url=BOTFATHER_URL)
    cancel = button(
        t("menu.btn.cancel", locale), "cancel", callback_data="m:mirror:cancel"
    )
    await _answer(message, locale, "mirror.onboarding", [botfather], [cancel])
    await state.set_state(MirrorState.waiting_for_token)


@router.message(Command("unmirror"))
async def cmd_unmirror(message: Message):
    locale = await get_locale(message.from_user.id)
    if not await disconnect_mirror(message.from_user.id):
        await _answer(message, locale, "mirror.not_connected")
        return
    again = button(
        t("menu.btn.mirror_add", locale), "add", callback_data="m:mirror:add"
    )
    await _answer(message, locale, "mirror.disconnected", [again])


@router.message(Command("cancel"), StateFilter(MirrorState.waiting_for_token))
async def cmd_cancel(message: Message, state: FSMContext):
    locale = await get_locale(message.from_user.id)
    await state.clear()
    await _answer(message, locale, "mirror.cancelled")


@router.message(StateFilter(MirrorState.waiting_for_token))
async def on_token_received(message: Message, state: FSMContext):
    locale = await get_locale(message.from_user.id)
    token = message.text.strip() if message.text else ""

    try:
        username = await connect_mirror(message.from_user.id, token)
    except MirrorSetupError as exc:
        if exc.code != "invalid_format":
            await _erase_token_message(message)
        key = _ERROR_KEYS.get(exc.code, "mirror.connection_failed")
        await _answer(message, locale, key)
        return

    await _erase_token_message(message)
    await state.clear()
    await _answer(message, locale, "mirror.connected_success", username=username)
