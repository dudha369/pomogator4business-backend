"""Жизненный цикл клиентов юзербота. Без aiogram.

Одна фоновая задача на процесс: берёт advisory lock, затем сверяет БД и работающие
клиенты (reconcile). БД — шина команд: API только пишет статус (`removing`, новая
сессия), а запуск, остановку и `log_out` выполняет процесс, держащий блокировку. Так
сессия никогда не работает в двух процессах сразу.

Потеряна блокировка — все клиенты останавливаются немедленно; затем попытки взять её
снова. Сбой клиента — перезапуск с экспоненциальной паузой.

Подключение и отключение каждого владельца — отдельная задача с таймаутами: зависший
клиент не держит ни остальных, ни heartbeat блокировки."""

import asyncio
import contextlib
import importlib
import logging
import time

from app.features.admin import gate
from app.features.limits import modules
from app.features.userbot import events, queries
from app.features.userbot.errors import FloodWait, SessionRevoked
from app.features.userbot.lock import make_lock
from app.platform.tasks import spawn
from app.platform.ttl_cache import on_clear, on_write
from config import settings

logger = logging.getLogger("bot.userbot")

_DIALOGS_TTL = 120  # секунд: список диалогов для экрана выбора чатов
LOCK_RETRY = 15  # пауза между попытками взять блокировку
TICK = 10  # heartbeat блокировки (отдельное соединение, таблиц не читает)
RECONCILE_EVERY = 300  # страховка; обычно сверку будит запись в таблицу (`WAKE_TABLES`)
# от этих таблиц зависит, какие клиенты должны работать
WAKE_TABLES = (
    "userbot_sessions",
    "bans",
    "app_flags",
    "admin_users",
    "user_labels",
    "owner_plans",
    "plan_features",
    "admin_test_state",
)
BACKOFF_MIN, BACKOFF_MAX = 5, 300
ALERT_AFTER_FAILURES = 3  # столько подряд неудач — предупреждение владельцу
CONNECT_TIMEOUT = 30
LOGOUT_TIMEOUT = 20  # подключение и log_out вместе; дальше строка удаляется силой
CLOSE_TIMEOUT = 5
RECONCILE_WAIT = 2  # быстрые задачи дожидаемся, медленные доделываются в фоне


class _Slot:
    """Запущенный клиент одного владельца."""

    def __init__(self, owner_id: int, client):
        self.owner_id = owner_id
        self.client = client
        self.watch: asyncio.Task | None = None
        self.dialogs: tuple[float, list] | None = None  # (когда получены, список)


class UserbotManager:
    def __init__(self, client_factory=None, lock_factory=make_lock):
        self._client_factory = client_factory or _default_client
        self._lock_factory = lock_factory
        self.slots: dict[int, _Slot] = {}
        self._failures: dict[int, int] = {}
        self._next_try: dict[int, float] = {}
        self._wake = asyncio.Event()
        self._jobs: dict[int, tuple[str, asyncio.Task]] = {}
        self.holds_lock = False

    # --- публичное ---------------------------------------------------------------

    def is_running(self, owner_id: int) -> bool:
        return owner_id in self.slots

    def client(self, owner_id: int):
        """Работающий клиент этого процесса или None."""
        slot = self.slots.get(owner_id)
        return slot.client if slot else None

    def nudge(self) -> None:
        """Сверить БД сейчас, а не ждать."""
        self._wake.set()

    async def run(self) -> None:
        if not settings.USERBOT_CONFIGURED:
            logger.info("Юзербот выключен: TELEGRAM_API_ID/HASH не заданы")
            return
        await self._preload()
        while True:
            lock = self._lock_factory()
            try:
                if not await lock.acquire():
                    await asyncio.sleep(LOCK_RETRY)
                    continue
                self.holds_lock = True
                logger.info("Блокировка юзербота получена")
                await queries.reset_connected()  # флаги умершего процесса
                await self._serve(lock)
            except asyncio.CancelledError:
                await self.stop_all()
                raise
            except Exception:
                logger.exception("Цикл юзербота упал")
            finally:
                self.holds_lock = False
                await self.stop_all()
                await lock.release()
            await asyncio.sleep(LOCK_RETRY)

    async def stop_all(self) -> None:
        jobs = [task for _, task in self._jobs.values()]
        self._jobs.clear()
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.gather(*(self._stop(owner_id) for owner_id in list(self.slots)))

    async def _preload(self) -> None:
        """Первый импорт Telethon на слабом CPU долгий: делаем его при старте, а не
        после нажатия «Согласен»."""
        if self._client_factory is not _default_client:
            return
        started = time.monotonic()
        try:
            await asyncio.to_thread(
                importlib.import_module, "app.features.userbot.telethon_adapter"
            )
        except Exception:
            logger.exception("Telethon не импортируется")
            return
        logger.info("Telethon загружен за %.1fс", time.monotonic() - started)

    # --- цикл --------------------------------------------------------------------

    async def _serve(self, lock) -> None:
        due = 0.0
        while True:
            if not await lock.check():
                logger.warning("Блокировка юзербота потеряна: клиенты остановлены")
                return
            if self._wake.is_set() or time.monotonic() >= due:
                self._wake.clear()  # до сверки: событие во время неё не потеряется
                await self.reconcile()
                due = self._next_due()
            pause = min(TICK, max(due - time.monotonic(), 0.1))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=pause)

    def _next_due(self) -> float:
        """Когда сверять без будильника: ближайший повтор после сбоя или страховка."""
        now = time.monotonic()
        retries = (at for at in self._next_try.values() if at > now)
        return min([now + RECONCILE_EVERY, *retries])

    async def reconcile(self) -> None:
        wanted = set(await queries.owners_with_status("active"))
        for owner_id in await queries.owners_with_status("removing"):
            wanted.discard(owner_id)
            # после сбоя отключения ждём паузу: его же запись снова будит сверку
            if time.monotonic() >= self._next_try.get(owner_id, 0):
                self._run_job(owner_id, "remove", self._remove)
        removing = {o for o, (kind, _) in self._jobs.items() if kind == "remove"}
        wanted = {o for o in wanted if await self.allowed(o)}
        for owner_id, (kind, task) in list(self._jobs.items()):
            if kind == "start" and owner_id not in wanted:
                task.cancel()
                del self._jobs[owner_id]
        for owner_id in list(self.slots):
            if owner_id not in wanted and owner_id not in removing:
                await self._stop(owner_id)
        for owner_id in wanted - set(self.slots):
            if time.monotonic() >= self._next_try.get(owner_id, 0):
                self._run_job(owner_id, "start", self._start)
        if self._jobs:
            tasks = [task for _, task in self._jobs.values()]
            await asyncio.wait(tasks, timeout=RECONCILE_WAIT)

    def _run_job(self, owner_id: int, kind: str, action) -> None:
        """Одна задача на владельца; отключение вытесняет идущее подключение."""
        current = self._jobs.get(owner_id)
        previous = current[1] if current else None
        if current:
            if current[0] == kind:
                return
            current[1].cancel()
        task = spawn(
            self._job(owner_id, action, previous), name=f"userbot-{kind}-{owner_id}"
        )
        self._jobs[owner_id] = (kind, task)
        task.add_done_callback(lambda done: self._job_done(owner_id, done))

    def _job_done(self, owner_id: int, task: asyncio.Task) -> None:
        if (current := self._jobs.get(owner_id)) and current[1] is task:
            del self._jobs[owner_id]

    async def _job(self, owner_id: int, action, previous=None) -> None:
        if previous:  # пока отменённое подключение не закрылось, сессия занята
            await asyncio.wait([previous])
        try:
            await action(owner_id)
        except Exception as exc:  # сбой одного владельца не роняет цикл
            logger.exception("Задача юзербота упала")
            await self._failed(owner_id, type(exc).__name__)

    @staticmethod
    async def allowed(owner_id: int) -> bool:
        """Забаненный или выключенный kill-switch'ем юзербот не работает; сессия остаётся."""
        if owner_id in await gate.active_bans():
            return False
        if not await gate.feature_on("userbot", owner_id):
            return False
        # тариф перестал включать юзербот: клиент останавливается, сессия остаётся
        return await modules.background_allowed(owner_id, "userbot")

    # --- один клиент -------------------------------------------------------------

    async def _start(self, owner_id: int) -> None:
        session = await queries.get_session_string(owner_id)
        if session is None:
            await self._failed(owner_id, "no_session")
            return
        client = self._client_factory(session)
        started = time.monotonic()
        logger.info("Юзербот %s: подключение", owner_id)
        keep = False
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                user_id, _ = await client.connect()
                info = await queries.get_info(owner_id)
                if info and info["tg_user_id"] not in (None, user_id):
                    raise SessionRevoked("foreign")  # в строке сессия чужого аккаунта
                await client.listen(events.Sink(owner_id))
            keep = True
        except SessionRevoked:
            await self._revoked(owner_id)
            return
        except TimeoutError:
            await self._failed(owner_id, "timeout")
            return
        except FloodWait as exc:
            await self._failed(owner_id, "FloodWait", wait=exc.seconds)
            return
        except Exception as exc:
            await self._failed(owner_id, type(exc).__name__)
            return
        finally:  # и при отмене задачи: полуподключённого клиента не оставляем
            if not keep:
                await self._close(client)
        slot = _Slot(owner_id, client)
        slot.watch = spawn(self._watch(slot), name=f"userbot-watch-{owner_id}")
        self.slots[owner_id] = slot
        # список диалогов заодно наполняет кэш сущностей: без него обновления каналов не идут
        spawn(self._prime_dialogs(owner_id), name=f"userbot-dialogs-{owner_id}")
        self._failures.pop(owner_id, None)
        await queries.set_connected(owner_id, True)
        logger.info(
            "Юзербот %s подключён за %.1fс", owner_id, time.monotonic() - started
        )

    async def dialogs(self, owner_id: int) -> list | None:
        """Диалоги аккаунта живым запросом (кэш на пару минут). None — клиент этого
        процесса сейчас не работает (нет сессии, не подключён, окно деплоя)."""
        slot = self.slots.get(owner_id)
        if slot is None:
            return None
        if slot.dialogs and time.monotonic() - slot.dialogs[0] < _DIALOGS_TTL:
            return slot.dialogs[1]
        items = await slot.client.list_dialogs(settings.USERBOT_DIALOGS_MAX)
        slot.dialogs = (time.monotonic(), items)
        return items

    async def _prime_dialogs(self, owner_id: int) -> None:
        try:
            await self.dialogs(owner_id)
        except Exception as exc:
            logger.warning("Диалоги юзербота не загружены (%s)", type(exc).__name__)

    async def _watch(self, slot: _Slot) -> None:
        """Telethon сам переподключается; сюда доходит окончательная потеря связи."""
        try:
            await slot.client.wait_disconnected()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Юзербот %s: ошибка связи (%s)", slot.owner_id, type(exc).__name__
            )
        if self.slots.get(slot.owner_id) is slot:
            self.slots.pop(slot.owner_id, None)
            await self._close(slot.client)
            await self._failed(slot.owner_id, "disconnected")
            self.nudge()

    async def _stop(self, owner_id: int) -> None:
        slot = self.slots.pop(owner_id, None)
        if slot is None:
            return
        if slot.watch:
            slot.watch.cancel()
        try:
            if slot.client.session_changed():  # смена DC: сохраняем новую строку
                await queries.update_session_string(
                    owner_id, slot.client.session_string()
                )
        except Exception:
            logger.warning("Не удалось сохранить обновлённую сессию %s", owner_id)
        await self._close(slot.client)
        try:
            await queries.set_connected(owner_id, False)
        except Exception as exc:  # блокировку теряем и из-за недоступной БД
            logger.warning("Статус юзербота не сброшен (%s)", type(exc).__name__)

    @staticmethod
    async def _close(client) -> None:
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await client.close()
        except Exception as exc:
            logger.warning("Клиент юзербота не закрылся (%s)", type(exc).__name__)

    async def _remove(self, owner_id: int) -> None:
        """Владелец отключил юзербота: завершаем сеанс в Telegram и стираем строку.

        Не вышло за `LOGOUT_TIMEOUT` — строка всё равно стирается, а владельца просим
        закрыть сеанс в «Устройствах» самому."""
        started = time.monotonic()
        logger.info("Юзербот %s: отключение", owner_id)
        await self._stop(owner_id)
        left = False  # сеанс мог остаться живым на стороне Telegram
        client = None
        try:
            if session := await queries.get_session_string(owner_id):
                client = self._client_factory(session)
                async with asyncio.timeout(LOGOUT_TIMEOUT):
                    await client.connect()
                    left = not await client.log_out()
        except SessionRevoked:
            pass  # завершать уже нечего
        except Exception as exc:
            left = True
            logger.warning("log_out %s не выполнен (%s)", owner_id, type(exc).__name__)
        finally:
            if client:
                await self._close(client)
        await queries.delete_session(owner_id)
        self._failures.pop(owner_id, None)
        self._next_try.pop(owner_id, None)
        if left:
            await _report(owner_id, "userbot_logout_failed")
        logger.info(
            "Юзербот %s отключён за %.1fс, сеанс %s",
            owner_id,
            time.monotonic() - started,
            "мог остаться" if left else "завершён",
        )

    async def _revoked(self, owner_id: int) -> None:
        await queries.set_status(owner_id, "revoked", error="revoked")
        self._failures.pop(owner_id, None)
        await _report(owner_id, "userbot_session_revoked")

    async def _failed(self, owner_id: int, error: str, *, wait: int = 0) -> None:
        count = self._failures.get(owner_id, 0) + 1
        self._failures[owner_id] = count
        # Telegram назвал паузу сам (FloodWait) — раньше не пробуем
        delay = max(wait, min(BACKOFF_MAX, BACKOFF_MIN * 2 ** (count - 1)))
        self._next_try[owner_id] = time.monotonic() + delay
        await queries.set_connected(owner_id, False, error[:64])
        logger.warning(
            "Юзербот %s: сбой #%s (%s), повтор через %sс", owner_id, count, error, delay
        )
        if count == ALERT_AFTER_FAILURES:
            await _report(owner_id, "userbot_disconnected")


def _default_client(session: str):
    from app.features.userbot.telethon_adapter import RunningClient

    return RunningClient(session)


async def _report(owner_id: int, code: str) -> None:
    from app.features.alerts.bot import report

    await report(owner_id, code)


manager = UserbotManager()
on_write(WAKE_TABLES, manager.nudge)
on_clear(manager.nudge)
