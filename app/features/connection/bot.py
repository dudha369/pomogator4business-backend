import logging

from aiogram import Bot, Router
from aiogram.types import BusinessConnection

from app.features.connection import live, notices
from app.features.connection.service import adopt_previous_connection
from app.platform.utils import log_suppressed
from db.models.connection import get_connection, upsert_connection

logger = logging.getLogger("bot.connection")
router = Router(name="connection")


@router.business_connection()
async def on_business_connection(connection: BusinessConnection, bot: Bot):
    previous = await get_connection(connection.id)
    await upsert_connection(**live.connection_fields(connection))

    if previous is None and connection.is_enabled:
        # новое подключение (например, после переподключения бота в настройках
        # Telegram): переносим данные со старого, чтобы архив и настройки не пропали
        try:
            await adopt_previous_connection(connection.id, connection.user.id)
        except Exception:
            logger.exception("Не удалось перенести данные на новое подключение")

    fields = live.connection_fields(connection)
    owner_id, chat_id = connection.user.id, connection.user_chat_id
    was_enabled = bool(previous and previous["is_enabled"])
    if connection.is_enabled == was_enabled:
        if connection.is_enabled:  # изменились только разрешения
            try:
                await notices.rights_changed(
                    bot, owner_id, chat_id, fields["rights_json"]
                )
            except Exception:
                log_suppressed("app/features/connection/bot.py:rights")
        return

    try:
        await notices.post(
            bot, owner_id, chat_id, connection.is_enabled, fields["rights_json"]
        )
    except Exception:
        log_suppressed("app/features/connection/bot.py:notice")

    if connection.is_enabled:
        try:  # подключили мимо /start: просим согласие (запись архива не блокируется)
            from app.features.menu.bot import prompt_consent

            await prompt_consent(bot, owner_id, chat_id)
        except Exception:
            logger.exception("Не удалось запросить согласие после подключения")
        from app.features.billing.start import on_business_connected

        await on_business_connected(bot, owner_id, chat_id)
