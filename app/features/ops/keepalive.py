"""Редкий лёгкий запрос к БД, чтобы бесплатный хост не счёл сервис неактивным.

Aiven Free выключает сервис «без значимой активности» (письмо заранее, критерий не
опубликован). Фоновые циклы теперь в простое БД не трогают, поэтому без этого цикла база
может уснуть, пока бот ждёт сообщений. `SELECT` из реальной таблицы раз в
`DB_KEEPALIVE_MINUTES` (по умолчанию 30; 0 — выключено, нужно только на хостах без
такого правила). Стоимость: ~2 запроса в час. Побочно держит соединение пула живым."""

import asyncio
import logging

from tortoise import Tortoise

from config import settings

logger = logging.getLogger("bot.ops")


async def ping() -> None:
    await Tortoise.get_connection("default").execute_query_dict(
        "SELECT version FROM aerich LIMIT 1"
    )


async def run_keepalive() -> None:
    minutes = settings.DB_KEEPALIVE_MINUTES
    if minutes <= 0:
        return
    while True:
        await asyncio.sleep(minutes * 60)
        try:
            await ping()
        except Exception as exc:  # лог без exc_info: сбой БД покажет проверка здоровья
            logger.warning("Keepalive БД: запрос не прошёл (%s)", type(exc).__name__)
