import asyncio

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import Message

from app.platform.i18n import t
from app.platform.spam_control import clamp, is_spam_active, start_spam, stop_spam
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

router = Router(name="mirror_spam")

_MAX_COUNT = 5000
_MIN_DELAY = 0.1
_MAX_DELAY = 60
_DEFAULT_STEP_DELAY = 0.15


async def _notify_owner(bot: Bot, owner_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id=owner_id, text=text, parse_mode="html")
    except Exception:
        log_suppressed("app/features/mirror/mirror_bot/spam.py:20")


async def _text(owner_id: int, key: str, **kwargs) -> str:
    return t(key, await get_locale(owner_id), **kwargs)


async def _answer(message: Message, owner_id: int, key: str) -> None:
    await message.answer(await _text(owner_id, key), parse_mode="html")


async def _clamp_notice(owner_id: int, requested: int, count: int) -> str:
    return await _text(
        owner_id,
        "mirror.spam.clamped",
        requested=requested,
        count=count,
        limit=_MAX_COUNT,
    )


async def _send_sequence(
    bot: Bot, owner_id: int, chat_id: int, items, delay: float
) -> None:
    """items — список того, что отправлять по одному сообщению за раз."""
    if is_spam_active(f"mirror:{owner_id}"):
        await _notify_owner(bot, owner_id, await _text(owner_id, "mirror.spam.running"))
        return

    start_spam(f"mirror:{owner_id}")
    try:
        for item in items:
            try:
                await bot.send_message(chat_id=chat_id, text=item)
            except TelegramForbiddenError:
                text = await _text(owner_id, "mirror.spam.blocked")
                await _notify_owner(bot, owner_id, text)
                return
            except Exception:
                continue
            await asyncio.sleep(delay)
    finally:
        stop_spam(f"mirror:{owner_id}")


@router.message(F.text.regexp(r"^\.spam(\s|$)"))
async def cmd_spam(message: Message, bot: Bot, owner_id: int):
    if message.from_user.id != owner_id:
        return

    parts = message.text.split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await _answer(message, owner_id, "mirror.spam.usage")
        return

    requested = int(parts[1])
    text = parts[2]
    if requested <= 0:
        return

    count = clamp(requested, _MAX_COUNT)
    if count < requested:
        notice = await _clamp_notice(owner_id, requested, count)
        await _notify_owner(bot, owner_id, notice)

    await _send_sequence(bot, owner_id, message.chat.id, [text] * count, 0.05)


@router.message(F.text.regexp(r"^\.dspam(\s|$)"))
async def cmd_dspam(message: Message, bot: Bot, owner_id: int):
    if message.from_user.id != owner_id:
        return

    parts = message.text.split(maxsplit=3)
    if len(parts) < 4:
        await _answer(message, owner_id, "mirror.dspam.usage")
        return

    try:
        delay = float(parts[1])
    except ValueError:
        await _answer(message, owner_id, "mirror.spam.delay")
        return

    if not parts[2].isdigit():
        await _answer(message, owner_id, "mirror.spam.count")
        return

    delay = max(_MIN_DELAY, min(delay, _MAX_DELAY))
    requested = int(parts[2])
    text = parts[3]
    if requested <= 0:
        return

    count = clamp(requested, _MAX_COUNT)
    if count < requested:
        notice = await _clamp_notice(owner_id, requested, count)
        await _notify_owner(bot, owner_id, notice)

    await _send_sequence(bot, owner_id, message.chat.id, [text] * count, delay)


@router.message(F.text.regexp(r"^\.wspam(\s|$)"))
async def cmd_wspam(message: Message, bot: Bot, owner_id: int):
    if message.from_user.id != owner_id:
        return

    text = message.text[len(".wspam") :].strip()
    if not text:
        await _answer(message, owner_id, "mirror.wspam.usage")
        return

    all_words = text.split()
    words = all_words[:_MAX_COUNT]
    if len(all_words) > _MAX_COUNT:
        notice = await _clamp_notice(owner_id, len(all_words), len(words))
        await _notify_owner(bot, owner_id, notice)

    await _send_sequence(bot, owner_id, message.chat.id, words, _DEFAULT_STEP_DELAY)


@router.message(F.text.regexp(r"^\.lspam(\s|$)"))
async def cmd_lspam(message: Message, bot: Bot, owner_id: int):
    if message.from_user.id != owner_id:
        return

    text = message.text[len(".lspam") :].strip()
    if not text:
        await _answer(message, owner_id, "mirror.lspam.usage")
        return

    all_chars = [char for char in text if not char.isspace()]
    chars = all_chars[:_MAX_COUNT]
    if len(all_chars) > _MAX_COUNT:
        notice = await _clamp_notice(owner_id, len(all_chars), len(chars))
        await _notify_owner(bot, owner_id, notice)

    await _send_sequence(bot, owner_id, message.chat.id, chars, _DEFAULT_STEP_DELAY)
