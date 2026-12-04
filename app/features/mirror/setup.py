import re
import time

from aiogram import Bot as AiogramBot

from app.features.admin import gate
from app.features.alerts import service as alerts
from app.features.limits.bot import enforce
from app.features.mirror.manager import MirrorStartError, mirror_manager
from app.features.mirror.queries import delete_mirror, get_mirror, save_mirror
from app.features.security import signals
from app.platform.crypto import encrypt_token

_TOKEN_PATTERN = re.compile(r"^\d+:[A-Za-z0-9_-]{30,50}$")


class MirrorSetupError(Exception):
    def __init__(self, code: str):
        self.code = code  # "invalid_format" | "connection_failed" | "start_failed" | "limit_reached" | "feature_disabled"
        super().__init__(code)


async def connect_mirror(owner_id: int, token: str) -> str:
    """Проверяет и подключает токен зеркала. Возвращает username подключённого
    бота. И бот-команда /mirror, и веб-апп дёргают эту единую функцию —
    без дублирования логики проверки токена в двух местах."""
    signals.record(owner_id, "mirror_attempt")
    token = token.strip()
    if not _TOKEN_PATTERN.match(token):
        raise MirrorSetupError("invalid_format")
    # зеркало одно на владельца (MirrorBot.owner_id — ключ) и заменяется новым,
    # поэтому «уже подключённых, кроме заменяемого» всегда 0
    if not await gate.feature_on("mirrors", owner_id):
        raise MirrorSetupError("feature_disabled")
    if not await enforce(owner_id, "mirrors", current=0):
        raise MirrorSetupError("limit_reached")

    test_bot = AiogramBot(token=token)
    try:
        me = await test_bot.get_me()
    except Exception as exc:
        raise MirrorSetupError("connection_failed") from exc
    finally:
        await test_bot.session.close()

    # сначала запуск, потом запись в БД: при неудаче в БД не остаётся «подключённого»
    # зеркала, которого на деле нет, а прежнее рабочее зеркало не затрагивается
    try:
        await mirror_manager.start_mirror(owner_id, token, drop_pending=True)
    except MirrorStartError as exc:
        raise MirrorSetupError("start_failed") from exc
    await save_mirror(
        owner_id, encrypt_token(token), me.id, me.username, int(time.time())
    )
    await alerts.resolve(owner_id, "mirror_not_running")
    return me.username


async def disconnect_mirror(owner_id: int) -> bool:
    """Останавливает и удаляет зеркало владельца (бот, меню и мини-приложение).
    True — зеркало было."""
    existing = await get_mirror(owner_id)
    await mirror_manager.stop_mirror(owner_id)
    await delete_mirror(owner_id)
    await alerts.resolve(owner_id, "mirror_not_running")
    return bool(existing)
