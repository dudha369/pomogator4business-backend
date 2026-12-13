"""Режим тестирования (задача 37): часть, которой нужен aiogram. Общая для бота и REST.

Образцы уведомлений рисуются теми же шаблонами, что настоящие предупреждения, но уходят
напрямую в личку администратору: в `alerts` ничего не пишется, пауз и счётчиков нет."""

import asyncio
import logging
import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup

from app.features.admin import service, testing
from app.features.alerts.bot import render_text
from app.features.alerts.catalog import CATALOG
from app.features.alerts.models import Alert
from app.features.limits import bot as limits_bot
from app.platform.i18n import LOCALES, t
from app.platform.telegram.buttons import button
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")

_PAUSE = 0.4  # Telegram не любит пачку сообщений в один чат без пауз
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
# вымышленные значения для подстановок; неизвестная подстановка получает «…»
_FICTION = {
    "name": "test",
    "reason": "test",
    "headline": "Test",
    "sender": "Test",
    "display": "example.com",
    "url": "https://example.test/path",
    "domain": "example.test",
    "verdict": "test",
    "attribution": "",
    "sha": "0123456789abcdef",
    "size": "1.0",
    "label": "Test",
    "limit": "3",
    "plan": "free",
    "effect": "…",
}
_PLAN_CODES = ("limit_reached", "module_locked")


def main_bot():
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    return bot


def sample_details(code: str) -> dict[str, str]:
    """Подстановки, нужные шаблону кода, с вымышленными значениями."""
    ru = LOCALES["ru"]
    template = ru.get(f"alert.{code}.title", "") + ru.get(f"alert.{code}.text", "")
    return {n: _FICTION.get(n, "…") for n in _PLACEHOLDER.findall(template)}


def sample_text(code: str, locale: str) -> tuple[str, bool]:
    """(текст образца, html?). Пометка «ТЕСТ» в начале."""
    alert = Alert(
        owner_id=0,
        code=code,
        kind=CATALOG[code].kind,
        details=sample_details(code),
        count=1,
        created_at=0,
        last_at=0,
        notified_at=0,
    )
    mark = t("adm.test.mark", locale)
    return f"{mark}\n\n{render_text(alert, locale)}", CATALOG[code].html


def sample_markup(code: str, locale: str) -> InlineKeyboardMarkup:
    """Только безопасные кнопки: «Тариф» и «Закрыть». Кнопок настоящих предупреждений
    (`al:`, `arl:` с удалением архива) у образцов нет: id предупреждения вымышленный."""
    rows = []
    if code in _PLAN_CODES:
        rows.append(
            [
                button(
                    t("alert.btn.plan", locale),
                    "plan",
                    callback_data="m:plan:new",
                )
            ]
        )
    rows.append(
        [
            button(
                t("adm.test.btn.close", locale),
                "cancel",
                callback_data="adm:t:x",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_samples(bot, actor: int, code: str | None = None) -> tuple[int, int]:
    """Образцы предупреждений себе: все коды каталога или один. (отправлено, не доставлено)."""
    if code is not None and code not in CATALOG:
        raise service.AdminError("bad_request")
    await service.authorize(actor, "test")
    locale = await get_locale(actor)
    sent = failed = 0
    for name in [code] if code else list(CATALOG):
        text, is_html = sample_text(name, locale)
        try:
            await bot.send_message(
                chat_id=actor,
                text=text,
                reply_markup=sample_markup(name, locale),
                parse_mode="HTML" if is_html else None,
            )
            sent += 1
        except TelegramAPIError as error:  # администратор мог остановить бота
            failed += 1
            logger.warning("Образец %s не доставлен: %s", name, error)
        await asyncio.sleep(_PAUSE)
    await service.audit(actor, "test_notify", actor, count=sent, failed=failed)
    return sent, failed


async def reset_data(actor: int) -> dict[str, int]:
    """Сброс тестовых данных + забыть «уже объявлено» в памяти процесса."""
    done = await testing.reset(actor)
    limits_bot.forget_reports(actor)
    return done


async def hint_onboarding(bot, actor: int) -> None:
    """Для REST: онбординг сброшен, бот просит отправить /start (в боте экран показывается
    сразу, подсказка не нужна)."""
    try:
        await bot.send_message(
            chat_id=actor, text=t("adm.test.onboarding_sent", await get_locale(actor))
        )
    except TelegramAPIError as error:
        logger.warning("Подсказка про /start не доставлена: %s", error)
