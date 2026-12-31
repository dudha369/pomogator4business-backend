"""Состояние юзербота для API и бота: единая логика, транспорты тонкие. Без aiogram."""

import asyncio
import time

from app.features.alerts.bot import report
from app.features.limits import modules
from app.features.security import signals
from app.features.userbot import login, queries
from app.features.userbot.manager import manager
from app.features.vault import service as vault
from config import settings

REMOVE_WAIT = 15  # сколько секунд ждём, пока процесс с блокировкой завершит сеанс


def unavailable_reason() -> str | None:
    """Почему вход невозможен: None — можно."""
    if not settings.USERBOT_CONFIGURED:
        return "not_configured"
    if not vault.enabled():  # строку сессии нельзя хранить открытым текстом
        return "no_encryption"
    return None


async def get_status(owner_id: int) -> dict:
    flow = login.get(owner_id)
    info = await queries.get_info(owner_id)
    status, error = "none", None
    if flow and flow.active:
        status = "login"
    elif info:
        status = await _row_status(owner_id, info)
        error = _why(status, info)
    return {
        "reason": unavailable_reason(),
        "status": status,
        "username": info["tg_username"] if info else None,
        "error": error,
        "login": flow.view() if flow and status in ("login", "none") else None,
    }


async def _row_status(owner_id: int, info: dict) -> str:
    if info["status"] != "active":
        return info["status"]  # revoked | removing
    if not await manager.allowed(owner_id):
        return "paused"  # бан, выключатель или тариф: сессия цела, клиент стоит
    return "connected" if info["connected"] else "connecting"


# last_error (имя исключения или метка менеджера) -> код причины для экранов
_WHY = {
    "timeout": "timeout",
    "TimeoutError": "timeout",
    "ConnectionError": "network",
    "OSError": "network",
    "disconnected": "network",
    "FloodWait": "flood",
}


def _why(status: str, info: dict) -> str | None:
    """Почему «подключается»/«отключается» затянулось; None — пока всё штатно."""
    if status not in ("connecting", "removing"):
        return None
    if not manager.holds_lock:
        return "waiting_lock"  # клиентов запускает только процесс с блокировкой
    last = info["last_error"]
    if status == "removing" or not last:
        return None
    return _WHY.get(last, "other")


async def start_login(owner_id: int) -> str | None:
    """None — вход начат; иначе код причины отказа."""
    signals.record(owner_id, "userbot_login")
    if reason := unavailable_reason():
        return reason
    if not (await modules.peek(owner_id, "userbot")).allowed:
        return "plan_locked"  # юзербот закрыт тарифом
    info = await queries.get_info(owner_id)
    if info and info["status"] == "active":
        return "already_connected"
    if info and info["status"] == "removing":
        return "removing"
    await login.start(owner_id, int(time.time()))
    return None


async def disconnect(owner_id: int) -> bool:
    """Отключить и удалить сессию: завершить сеанс в Telegram и стереть строку.

    False — строка ещё есть: процесс с блокировкой доделает в пределах своих таймаутов."""
    await login.cancel(owner_id)
    info = await queries.get_info(owner_id)
    if info is None:
        return True
    if info["status"] == "revoked" or not settings.USERBOT_CONFIGURED:
        await queries.delete_session(owner_id)  # завершать нечего или некому
        return True
    await queries.set_status(owner_id, "removing")
    manager.nudge()
    for _ in range(int(REMOVE_WAIT * 2)):
        if await queries.get_info(owner_id) is None:
            return True
        await asyncio.sleep(0.5)
    if manager.holds_lock:
        return False
    # выполнить некому: стираем сессию, а сеанс владелец закроет в «Устройствах».
    # Подключать клиента без блокировки нельзя — сессия может работать в другом процессе
    await queries.delete_session(owner_id)
    await report(owner_id, "userbot_logout_failed")
    return True
