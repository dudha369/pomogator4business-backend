"""Установка вебхука с повторами и сторожем: сетевой сбой при деплое не оставляет бота глухим."""

import asyncio
import logging

logger = logging.getLogger("bot.webhook")

RETRY_DELAYS = (2, 5, 15, 30, 60)
WATCHDOG_INTERVAL = 300


async def set_webhook_retry(
    bot, *, url: str, secret: str | None, allowed: list[str], delays=RETRY_DELAYS
) -> bool:
    """Ставит вебхук, при сбое повторяет с нарастающей паузой. True — установлен.

    drop_pending_updates не ставим: в очереди лежат deleted_business_messages,
    это суть архива."""
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            await bot.set_webhook(url=url, secret_token=secret, allowed_updates=allowed)
            return True
        except Exception:
            if delay is None:
                logger.exception("Не удалось установить вебхук %s", url)
                return False
            logger.warning(
                "Вебхук не установлен (попытка %s), повтор через %s с", attempt, delay
            )
            await asyncio.sleep(delay)
    return False


async def run_webhook_watchdog(
    bot, *, url: str, secret: str | None, allowed: list[str], interval=WATCHDOG_INTERVAL
) -> None:
    """Раз в interval секунд проверяет вебхук и ставит его заново, если пропал."""
    while True:
        await asyncio.sleep(interval)
        try:
            info = await bot.get_webhook_info()
            if info.url == url:
                continue
            logger.warning("Вебхук пропал (сейчас %r), ставлю заново", info.url)
            await set_webhook_retry(
                bot, url=url, secret=secret, allowed=allowed, delays=(2, 5)
            )
        except Exception:
            logger.warning("Проверка вебхука не удалась", exc_info=True)
