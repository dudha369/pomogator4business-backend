"""Шлюз доступа на уровне апдейта: бан, перерыв, закрытый доступ, согласие.

Один outer-middleware на Dispatcher (`dp.update`) видит ВСЕ виды апдейтов:
- личные сообщения и callback — владелец = автор;
- `business_*` и `deleted_business_messages` — владелец определяется по подключению;
- забаненный: бизнес-апдейты отбрасываются (архив не пишется, ответов нет), в личке — короткий
  ответ не чаще раза в 6 часов; данные не удаляются;
- заморожен: как мягкий перерыв — `data["restricted"]="frozen"`, архив пишется и уведомляет,
  команды стоят; в личке короткий ответ со сроком;
- полный перерыв: апдейты не-персонала отбрасываются; мягкий: `data["restricted"]="maintenance"` —
  конвейер доходит только до записи архива (`maintenance_gate`), уведомления архива работают;
- нет согласия с условиями текущей версии — `menu.consent_bot` (для всех, включая персонал).
Сбой самой проверки не должен ронять бота: логируем и пропускаем."""

import html
import logging
import time
from datetime import UTC, datetime

from aiogram import BaseMiddleware
from aiogram.types import InlineKeyboardMarkup, Message, Update

from app.features.admin import flags
from app.features.admin.gate import (
    Block,
    ban_of,
    freeze_of,
    registration_closed,
    user_block,
)
from app.features.admin.roles import is_staff
from app.features.games.callbacks import GAME_PREFIXES
from app.features.menu import consent_bot
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from config import settings
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")

NOTICE_EVERY = 6 * 3600
_noticed: dict[int, float] = {}


def fmt_until(until: int | None) -> str:
    return (
        datetime.fromtimestamp(until, UTC).strftime("%d.%m.%Y %H:%M") if until else ""
    )


async def block_text(block: Block, locale: str) -> str:
    """HTML-текст блокировки (причина экранируется)."""
    details = ""
    if block.message and block.message != "registration":
        details += t("admin.blocked.reason", locale, reason=html.escape(block.message))
    if block.until:
        details += t("admin.blocked.until", locale, until=fmt_until(block.until))
    if block.message == "registration":
        return t("admin.blocked.registration", locale)
    if block.code == "banned":
        return t("admin.blocked.banned", locale, details=details)
    if block.code == "frozen":
        return t("admin.blocked.frozen", locale, details=details)
    if block.code == "maintenance":
        return t("admin.blocked.maintenance", locale, details=details)
    return t("admin.blocked.closed", locale)


async def _subject(update: Update) -> tuple[int | None, str]:
    from app.features.vault.service import owner_of

    if message := update.message:
        return (message.from_user.id if message.from_user else None), "dm"
    if callback := update.callback_query:
        return callback.from_user.id, "dm"
    for kind in ("business_message", "edited_business_message"):
        if message := getattr(update, kind):
            return await owner_of(message.business_connection_id), "biz"
    if deleted := update.deleted_business_messages:
        return await owner_of(deleted.business_connection_id), "biz"
    if connection := update.business_connection:
        return connection.user.id, "conn"
    return None, "other"


def _support_markup(block: Block, locale: str) -> InlineKeyboardMarkup | None:
    """Кнопка «Связаться» под сообщением о заморозке, если задана `SUPPORT_URL`."""
    if block.code != "frozen" or not settings.SUPPORT_URL:
        return None
    contact = button(
        t("admin.blocked.contact", locale),
        "support",
        url=settings.SUPPORT_URL,
    )
    return InlineKeyboardMarkup(inline_keyboard=[[contact]])


async def _notify(update: Update, bot, block: Block) -> None:
    """Короткий ответ заблокированному в личке (callback — всплывающее окно)."""
    user_id = (update.message or update.callback_query).from_user.id
    locale = await get_locale(user_id)
    if callback := update.callback_query:
        key = f"admin.blocked.toast.{block.code}"
        await bot.answer_callback_query(
            callback.id, text=t(key, locale), show_alert=True
        )
        return
    now = time.monotonic()
    if now - _noticed.get(user_id, -NOTICE_EVERY) < NOTICE_EVERY:
        return
    _noticed[user_id] = now
    await bot.send_message(
        user_id,
        await block_text(block, locale),
        parse_mode="html",
        reply_markup=_support_markup(block, locale),
    )


class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Update, data):
        if getattr(event.message, "successful_payment", None):
            # деньги уже списаны: начисление не блокируется ни заморозкой, ни перерывом
            return await handler(event, data)
        try:
            user_id, kind = await _subject(event)
            if user_id is None:
                return await handler(event, data)
            if not await is_staff(user_id) and await _blocked(
                event, data, user_id, kind
            ):
                return None
            # согласие нужно всем, включая персонал (одно нажатие, доступ не теряется)
            if await consent_bot.blocked(event, data["bot"], user_id, kind):
                return None
        except Exception:
            logger.exception("Проверка доступа не удалась: апдейт пропущен дальше")
        return await handler(event, data)


async def _blocked(event: Update, data: dict, user_id: int, kind: str) -> bool:
    """Бан, заморозка, перерыв, закрытый доступ, ограничитель. True — апдейт отброшен;
    мягкие ограничения бизнес-апдейта пишутся в `data["restricted"]`."""
    if kind == "dm":
        game = _is_game_press(event)
        block = await user_block(user_id, guest=game)
        if block is None and event.message and await _new_and_closed(user_id):
            block = Block("not_allowed", "registration")
        if block:
            await _notify(event, data["bot"], block)
            return True
        return await _too_fast(event, user_id, data["bot"], game=game)
    if banned := await ban_of(user_id):
        logger.debug("апдейт забаненного владельца отброшен: %s", banned.code)
        return True
    if kind == "biz":
        if await freeze_of(user_id):
            data["restricted"] = "frozen"
        maintenance = await flags.maintenance()
        if maintenance and maintenance.active:
            if maintenance.mode == "full":
                return True
            data["restricted"] = "maintenance"
    return False


def _is_game_press(update: Update) -> bool:
    callback = update.callback_query
    return bool(callback and (callback.data or "").startswith(GAME_PREFIXES))


async def _too_fast(update: Update, user_id: int, bot, *, game: bool) -> bool:
    """Общий ограничитель личной переписки с ботом: сообщения и нажатия. Сверх нормы апдейт
    отбрасывается (нажатие получает короткий тост), в оценку риска идёт сигнал.
    Ходы в играх считаются отдельно, с большим порогом и без сигнала: они частые."""
    from app.features.security import limiter, signals

    scope, limit = (
        ("game", settings.SECURITY_GAME_PER_MINUTE)
        if game
        else ("dm", settings.SECURITY_DM_PER_MINUTE)
    )
    if limiter.hit(scope, user_id, limit) is None:
        return False
    if not game:
        signals.record(user_id, "rate_limited")
    if callback := update.callback_query:
        locale = await get_locale(user_id)
        await bot.answer_callback_query(
            callback.id, text=t("admin.blocked.toast.rate_limited", locale)
        )
    return True


async def _new_and_closed(user_id: int) -> bool:
    """Новый человек (нет в `bot_users`) при исчерпанном суточном лимите регистраций."""
    from app.features.menu.models import BotUser

    return (
        await registration_closed()
        and not await BotUser.filter(user_id=user_id).exists()
    )


async def maintenance_gate(handler, message: Message, data):
    """Шаг конвейера после записи в историю: при мягком перерыве или заморозке дальше (команды, автоответчик,
    эхо, Linkscan…) цепочка не идёт. Архивные уведомления живут в отдельных роутерах."""
    if data.get("restricted"):
        return None
    return await handler(message, data)
