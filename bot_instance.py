from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

from app.features.admin.bot import router as admin_router
from app.features.admin.middleware import AccessMiddleware
from app.features.ai.bot import router as ai_drafts_router
from app.features.alerts.bot import router as alerts_router
from app.features.archive.bot import router as archive_router
from app.features.billing.bot import router as billing_router
from app.features.broadcast.bot import router as broadcast_router
from app.features.broadcast.bot_cb import router as broadcast_cb_router
from app.features.connection.bot import router as connection_router
from app.features.games.bot import router as games_router
from app.features.gifts.probe import GiftProbeMiddleware
from app.features.history.outgoing import install_outgoing_recorder
from app.features.linkscan.bot import router as linkscan_router
from app.features.menu.bot import router as menu_router
from app.features.mirror.bot import router as mirror_router
from app.features.ops.bot import router as ops_router
from app.features.ops.middleware import OpsContextMiddleware
from app.features.scamcheck.bot import router as scamcheck_router
from app.features.security.bot import router as security_router
from app.features.ui_stickers.bot import router as ui_stickers_router
from app.features.userbot.bot import router as userbot_router
from app.features.watch.bot import router as watch_router
from app.features.weblogin.bot import router as weblogin_router
from app.platform.telegram.dm import router as bot_commands_router
from app.platform.telegram.emoji_middleware import install_emoji_middleware
from app.platform.telegram.middleware import UpdateLoggingMiddleware
from app.platform.telegram.pipeline import router as business_messages_router
from app.platform.telegram.self_actions import install_edit_marker
from app.platform.telegram.settings_links import install_settings_link_middleware
from config import settings

# разметку указываем явно (parse_mode="html") там, где она есть; превью ссылок выключены
# глобально, где оно нужно — LinkPreviewOptions(is_disabled=False)
bot = Bot(
    token=settings.BOT_TOKEN,
    default=DefaultBotProperties(link_preview_is_disabled=True),
)
install_emoji_middleware(bot)
install_settings_link_middleware(bot)
install_edit_marker(bot)
install_outgoing_recorder(bot)
dp = Dispatcher(storage=MemoryStorage())


def setup_routes() -> Dispatcher:
    dp.update.outer_middleware(OpsContextMiddleware("bot"))
    dp.update.outer_middleware(UpdateLoggingMiddleware())
    dp.update.outer_middleware(AccessMiddleware())  # бан, перерыв, закрытый доступ
    dp.update.outer_middleware(
        GiftProbeMiddleware()
    )  # разведка: формы апдейтов про подарки

    dp.include_router(connection_router)
    dp.include_router(business_messages_router)
    dp.include_router(
        linkscan_router
    )  # до архива: смотрит правки, ничего не перехватывая
    dp.include_router(archive_router)
    dp.include_router(alerts_router)
    dp.include_router(
        scamcheck_router
    )  # кнопка `sc:off` под уведомлением о собеседнике
    dp.include_router(ops_router)
    dp.include_router(billing_router)  # оплата Stars: до панели и меню
    dp.include_router(admin_router)  # /admin и ввод текста панели: до меню
    dp.include_router(broadcast_router)  # ввод текста, медиа и кнопок рассылок (FSM)
    dp.include_router(broadcast_cb_router)  # кнопки рассылок `bc:` и блокировка бота
    dp.include_router(security_router)  # жалобы и заморозка (callbacks sec:)
    dp.include_router(
        weblogin_router
    )  # /start login_…: до меню, токен не должен попасть в БД
    dp.include_router(menu_router)  # до зеркала: /start работает и при вводе токена
    dp.include_router(mirror_router)
    dp.include_router(games_router)
    dp.include_router(userbot_router)
    dp.include_router(watch_router)
    dp.include_router(ui_stickers_router)
    dp.include_router(ai_drafts_router)
    dp.include_router(bot_commands_router)  # последним: см. docstring модуля

    return dp
