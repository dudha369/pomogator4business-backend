"""Есть ли подарок всё ещё у владельца бизнес-аккаунта (`getBusinessAccountGifts`).

Обмен на звёзды и скрытие подарка в профиле приходят одинаковой правкой; отличить их
можно только по списку подарков, где скрытые тоже есть."""

import asyncio
import json
import logging

logger = logging.getLogger("bot.gifts")

RIGHT = "can_view_gifts_and_stars"
MAX_PAGES = 20  # по 100 подарков
TIMEOUT = 10


def _allowed(connection) -> bool:
    try:
        rights = json.loads(connection.get("rights_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        return False
    return bool(rights.get(RIGHT))


async def _search(bot, connection_id: str, owned_gift_id: str) -> bool | None:
    offset = ""
    for _ in range(MAX_PAGES):
        page = await bot.get_business_account_gifts(
            business_connection_id=connection_id, offset=offset, limit=100
        )
        if any(g.owned_gift_id == owned_gift_id for g in page.gifts):
            return True
        offset = page.next_offset
        if not offset:
            return False
    return None


async def still_owned(bot, connection, owned_gift_id: str | None) -> bool | None:
    """True — подарок на месте, False — его больше нет, None — узнать не удалось."""
    if not owned_gift_id or not _allowed(connection):
        return None
    try:
        return await asyncio.wait_for(
            _search(bot, connection["connection_id"], owned_gift_id), TIMEOUT
        )
    except Exception as exc:  # без exc_info: отказ Telegram — не ошибка приложения
        logger.warning("Список подарков не получен: %s", type(exc).__name__)
        return None
