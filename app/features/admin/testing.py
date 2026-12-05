"""Режим тестирования администратора (задача 37). Без aiogram.

Правило одно: действие над СОБОЙ. Каждая функция принимает только `actor` (id берут из
initData или из апдейта Telegram, никогда из параметров запроса); целевого пользователя
в сигнатурах нет, поэтому «войти как пользователь» невозможно по построению.
Не затрагиваются: архив и его правила, подключения, ключи vault, сессия юзербота, платежи.
Действие и запись `admin_audit` пишутся в одной транзакции; в журнале — только категории,
числа и сроки."""

import time

from tortoise.transactions import in_transaction

from app.features.admin import service, test_state
from app.features.admin.roles import can, role_of
from app.features.alerts import service as alerts
from app.features.limits import queries as limits_queries
from app.features.menu import queries as menu_queries
from app.platform.ttl_cache import clear_all
from db.models.connection import Connection
from db.models.module_settings import count_disabled, enable_all
from db.models.user_locale import UserLocale

AdminError = service.AdminError


async def _allowed(actor: int) -> None:
    """Только чтение (предпросмотр): роль свежо, без счётчика действий."""
    if not can(await role_of(actor, fresh=True), "test"):
        raise AdminError("forbidden")


async def _connection_ids(actor: int) -> list[str]:
    return await Connection.filter(owner_id=actor).values_list(
        "connection_id", flat=True
    )


# --- подмена тарифа ---------------------------------------------------------------------


async def set_plan(actor: int, plan: str, hours: int) -> int:
    """Показывает интерфейс «как на тарифе X» на `hours` часов. Права администратора
    остаются (они от роли, а не от тарифа). Возвращает срок (unix-секунды)."""
    if plan not in test_state.TEST_PLANS or hours not in test_state.DURATIONS_HOURS:
        raise AdminError("bad_request")
    await service.authorize(actor, "test")
    until = int(time.time()) + hours * 3600
    async with in_transaction():
        await test_state.save(actor, plan=plan, plan_until=until)
        await service.audit(actor, "test_plan_set", actor, plan=plan, hours=hours)
    return until


async def clear_plan(actor: int) -> None:
    await service.authorize(actor, "test")
    async with in_transaction():
        await test_state.clear(actor, "plan")
        await service.audit(actor, "test_plan_clear", actor)


# --- имитация состояний (только отображение в меню) -------------------------------------


async def set_sim(actor: int, name: str, state: str) -> None:
    """Имитирует состояние статус-кнопки (бизнес-бот, юзербот, зеркало) на час.
    Настоящие таблицы не пишутся; `state == "ok"` снимает имитацию этой службы."""
    if name not in test_state.SIM_STATES:
        raise AdminError("bad_request")
    if state != "ok" and state not in test_state.SIM_STATES[name]:
        raise AdminError("bad_request")
    await service.authorize(actor, "test")
    current = await test_state.sim_of(actor)
    if state == "ok":
        current.pop(name, None)
    else:
        current[name] = state
    async with in_transaction():
        await test_state.save(
            actor, sim=current, sim_until=int(time.time()) + 3600 if current else None
        )
        await service.audit(actor, "test_sim_set", actor, service=name, state=state)


async def clear_sim(actor: int) -> None:
    await service.authorize(actor, "test")
    async with in_transaction():
        await test_state.clear(actor, "sim")
        await service.audit(actor, "test_sim_clear", actor)


# --- повторный онбординг ----------------------------------------------------------------


async def reset_onboarding(actor: int) -> None:
    """Язык (флаг «выбран») и согласие забываются: при следующем `/start` снова онбординг.
    Значение языка, архив, подключения, ключи и сессия юзербота не затрагиваются."""
    await service.authorize(actor, "test")
    async with in_transaction():
        await UserLocale.filter(owner_id=actor).update(language_chosen=False)
        await menu_queries.reset_consent(actor)
        await service.audit(actor, "test_onboarding_reset", actor)
    clear_all()


# --- сброс тестовых данных --------------------------------------------------------------


async def reset_preview(actor: int) -> dict[str, int]:
    """Что сбросится и сколько строк (перед подтверждением). Ничего не пишет."""
    await _allowed(actor)
    return {
        "counters": await limits_queries.count_usage(actor),
        "alerts": await alerts.count_all(actor),
        "modules": await count_disabled(await _connection_ids(actor)),
    }


async def reset(actor: int) -> dict[str, int]:
    """Счётчики использования, свои предупреждения и паузы, выключенные модули (по своим
    подключениям), текущая подмена и имитация. Чужие строки и архив недоступны по построению:
    все запросы фильтруются по `actor`."""
    await service.authorize(actor, "test")
    ids = await _connection_ids(actor)
    async with in_transaction():
        done = {
            "counters": await limits_queries.reset_usage(actor),
            "alerts": await alerts.delete_all(actor),
            "modules": await enable_all(ids),
        }
        await test_state.clear(actor, "plan", "sim")
        await service.audit(actor, "test_reset", actor, **done)
    clear_all()
    return done


async def status(actor: int) -> dict:
    """Экран «Тест»: подмена, имитация, что сбросится."""
    await _allowed(actor)
    return {**await test_state.snapshot(actor), "reset": await reset_preview(actor)}


__all__ = [
    "AdminError",
    "clear_plan",
    "clear_sim",
    "reset",
    "reset_onboarding",
    "reset_preview",
    "set_plan",
    "set_sim",
    "status",
]
