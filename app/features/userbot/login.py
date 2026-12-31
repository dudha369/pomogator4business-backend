"""Вход по QR: машина состояний на одного владельца. Без Telethon и aiogram.

Шлюз (`QrLoginGateway` из адаптера или подмена в тестах) даёт: `start() -> url`,
`wait(timeout) -> bool`, `recreate() -> url`, `password(pw)`, `identity()`,
`session_string()`, `close()`.

Состояние живёт в памяти процесса: при деплое вход надо начать заново (допустимо).
Пароль 2FA лежит в очереди только до `sign_in`, не логируется и не сохраняется."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.features.userbot import queries
from app.features.userbot.errors import (
    FloodWait,
    PasswordInvalid,
    PasswordNeeded,
    SessionRevoked,
)
from app.platform.tasks import spawn

logger = logging.getLogger("bot.userbot.login")

STEP_TTL = 30  # один сетевой шаг: подключение, проверка пароля
QR_TTL = 180  # ожидание сканирования
PASSWORD_TTL = 180  # ввод пароля: свой срок, сканирование его не съедает
QR_WAIT = 25  # QR-токен Telegram живёт около 30 с
MAX_PASSWORD_TRIES = 3
KEEP_FINISHED = 120  # сколько секунд показывать итог входа

STARTING, QR, PASSWORD, DONE, ERROR = "starting", "qr", "password", "done", "error"
ACTIVE_STATES = (STARTING, QR, PASSWORD)


@dataclass
class LoginFlow:
    owner_id: int
    consent_at: int
    state: str = STARTING
    qr_url: str | None = None
    # код: invalid_password, too_many_attempts, flood, expired, network, storage, failed
    error: str | None = None
    started: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    task: asyncio.Task | None = None
    passwords: asyncio.Queue = field(default_factory=asyncio.Queue)
    qr_version: int = 0  # растёт при каждом новом QR (бот перерисовывает картинку)
    checking: bool = False  # пароль отправлен в Telegram, ждём ответ
    revision: int = 0  # растёт при любом изменении, которое стоит показать
    _changed: asyncio.Event = field(default_factory=asyncio.Event)

    def bump(self) -> None:
        self.revision += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait_change(self, seen: int) -> None:
        if self.revision == seen:
            await self._changed.wait()

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES

    def view(self) -> dict:
        return {
            "state": self.state,
            "qr_url": self.qr_url if self.state == QR else None,
            "error": self.error,
            "checking": self.checking,
        }


flows: dict[int, LoginFlow] = {}


class _Stop(Exception):
    """Итог входа уже выставлен: дальше (сохранение) идти не надо."""


def get(owner_id: int) -> LoginFlow | None:
    flow = flows.get(owner_id)
    stale = (
        flow
        and not flow.active
        and flow.finished_at is not None
        and time.monotonic() - flow.finished_at > KEEP_FINISHED
    )
    if stale:
        flows.pop(owner_id, None)
        return None
    return flow


def _default_gateway():
    from app.features.userbot.telethon_adapter import QrLoginGateway

    return QrLoginGateway()


async def start(
    owner_id: int, consent_at: int, gateway_factory: Callable = _default_gateway
) -> LoginFlow:
    """Начать вход (или вернуть идущий). Предполагает, что доступность и согласие
    проверены вызывающим."""
    flow = get(owner_id)
    if flow and flow.active:
        return flow
    flow = LoginFlow(owner_id, consent_at)
    flows[owner_id] = flow
    flow.task = spawn(_run(flow, gateway_factory()), name=f"userbot-login-{owner_id}")
    return flow


async def submit_password(owner_id: int, password: str) -> bool:
    flow = get(owner_id)
    if not flow or flow.state != PASSWORD:
        return False
    if flow.checking:
        return True  # повторное нажатие: попытку не тратим
    flow.checking, flow.error = True, None
    flow.passwords.put_nowait(password)
    flow.bump()
    return True


async def cancel(owner_id: int) -> None:
    flow = flows.pop(owner_id, None)
    if flow and flow.task and not flow.task.done():
        flow.task.cancel()
    if flow:
        flow.bump()  # наблюдатель в чате увидит, что входа больше нет


def _finish(flow: LoginFlow, state: str, error: str | None = None) -> None:
    flow.state, flow.error, flow.finished_at = state, error, time.monotonic()
    flow.checking = False
    flow.bump()
    logger.info(
        "Вход %s: %s%s за %.1fс",
        flow.owner_id,
        state,
        f" ({error})" if error else "",
        flow.finished_at - flow.started,
    )


def _log_step(flow: LoginFlow, step: str) -> None:
    """Шаг входа и время от начала. Ни пароля, ни QR, ни строки сессии."""
    logger.info(
        "Вход %s: %s (%.1fс)", flow.owner_id, step, time.monotonic() - flow.started
    )


async def _net(awaitable):
    """Сетевой шаг с таймаутом: зависание — «нет связи», а не «время вышло»."""
    try:
        return await asyncio.wait_for(awaitable, timeout=STEP_TTL)
    except TimeoutError:
        raise ConnectionError("timeout") from None


async def _run(flow: LoginFlow, gateway) -> None:
    try:
        await _login(flow, gateway)
    except _Stop:
        pass
    except TimeoutError:
        _finish(flow, ERROR, "expired")
    except asyncio.CancelledError:
        raise
    except FloodWait:
        _finish(flow, ERROR, "flood")
    except SessionRevoked:
        _finish(flow, ERROR, "failed")
    except ConnectionError:
        _finish(flow, ERROR, "network")
    except Exception as exc:
        # тип ошибки без текста: в сообщении исключения не должно быть ничего лишнего
        logger.error("Вход юзербота не удался (%s)", type(exc).__name__)
        _finish(flow, ERROR, "failed")
    finally:
        await gateway.close()


async def _scan(flow: LoginFlow, gateway) -> None:
    while not await gateway.wait(QR_WAIT):
        flow.qr_url = await _net(gateway.recreate())
        flow.qr_version += 1
        flow.bump()


async def _login(flow: LoginFlow, gateway) -> None:
    _log_step(flow, "подключение")
    flow.qr_url = await _net(gateway.start())
    flow.state, flow.qr_version = QR, flow.qr_version + 1
    flow.bump()
    _log_step(flow, "QR готов")
    try:
        await asyncio.wait_for(_scan(flow, gateway), timeout=QR_TTL)
    except PasswordNeeded:
        _log_step(flow, "нужен пароль")
        await asyncio.wait_for(_password_step(flow, gateway), timeout=PASSWORD_TTL)
    _log_step(flow, "вход принят")
    await _save(flow, gateway)


async def _password_step(flow: LoginFlow, gateway) -> None:
    flow.state = PASSWORD
    flow.bump()
    for _ in range(MAX_PASSWORD_TRIES):
        password = await flow.passwords.get()
        try:
            await _net(gateway.password(password))
            return
        except PasswordInvalid:
            flow.checking, flow.error = False, "invalid_password"
            flow.bump()
    _finish(flow, ERROR, "too_many_attempts")
    raise _Stop


async def _save(flow: LoginFlow, gateway) -> None:
    user_id, username = await _net(gateway.identity())
    ok = await queries.save_session(
        flow.owner_id,
        gateway.session_string(),
        tg_user_id=user_id,
        username=username,
        consent_at=flow.consent_at,
    )
    if not ok:
        await gateway.log_out()  # иначе в «Устройствах» останется сеанс без хозяина
        _finish(flow, ERROR, "storage")
        return
    # сначала закрываем временного клиента: одна сессия не должна работать дважды
    await gateway.close()
    _finish(flow, DONE)
    from app.features.userbot.manager import manager

    manager.nudge()
