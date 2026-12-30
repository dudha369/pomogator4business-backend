"""Логика меню без aiogram: реестр пользователей, состояния статус-кнопок, шаги первого запуска.

Состояния «проблема» берутся из тех же проверок, что и предупреждения (`alerts.states`).
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.features.admin import activity as activity_state
from app.features.admin import test_state
from app.features.alerts.states import CHECKS
from app.features.menu import queries
from app.features.menu.consent import CONSENT_VERSION
from app.platform.ttl_cache import clear_all
from config import settings
from db.models.user_locale import get_timezone_offset, has_chosen_locale

# права, без которых бот не работает вовсе: нет чтения — не видно переписки (архив),
# нет ответов — не выполняются команды и автоответчик. Красная кнопка — только за них.
REQUIRED_RIGHTS = ("can_read_messages", "can_reply")
# остальные права нужны отдельным функциям: кнопка зелёная, на экране — пометка
OPTIONAL_RIGHTS = (
    "can_delete_sent_messages",
    "can_delete_all_messages",
    "can_edit_name",
    "can_edit_bio",
    "can_edit_profile_photo",
    "can_manage_stories",
    "can_view_gifts_and_stars",
)


class State(StrEnum):
    ok = "ok"  # зелёная
    off = "off"  # синяя: не подключено
    problem = "problem"  # красная


@dataclass(frozen=True)
class Status:
    state: State
    missing: tuple[str, ...] = ()  # нехватающие обязательные права (бизнес-бот)
    optional: tuple[str, ...] = ()  # нехватающие необязательные права (бизнес-бот)
    disabled: bool = False  # подключение есть, но выключено (бизнес-бот)


@dataclass(frozen=True)
class Statuses:
    business: Status
    userbot: Status | None  # None — юзербот на сервере выключен, кнопки нет
    mirror: Status


def _now() -> datetime:
    return datetime.now(UTC)


# --- реестр пользователей ----------------------------------------------------------------

# троттлинг и учёт дней живут в admin.activity (общие для бота и мини-приложения)
_last_touch = activity_state._last_touch


async def activity(
    user_id: int,
    username: str | None = None,
    name: str | None = None,
    *,
    profile: bool = False,
) -> None:
    """Отметка активности не чаще раза в BOT_USERS_TOUCH_MINUTES на пользователя."""
    await activity_state.seen(user_id, username, name, profile=profile)


async def register(
    user_id: int, source: str | None = None, start_arg: str | None = None
) -> bool:
    created = await queries.register(user_id, _now(), source, start_arg)
    activity_state.remember_touch(user_id)
    return created


async def toggle_reply_keyboard(user_id: int) -> bool:
    """Переключает reply-клавиатуру; новое значение."""
    user = await queries.get_user(user_id)
    enabled = not (user and user["reply_kb"])
    await queries.set_reply_kb(user_id, enabled)
    return enabled


async def reply_keyboard_enabled(user_id: int) -> bool:
    user = await queries.get_user(user_id)
    return bool(user and user["reply_kb"])


# --- согласие и первый запуск ----------------------------------------------------------------


async def needs_consent(user_id: int) -> bool:
    user = await queries.get_user(user_id)
    return not user or (user["consent_version"] or 0) < CONSENT_VERSION


async def accept_consent(user_id: int) -> None:
    await register(user_id)  # строка могла отсутствовать (подключение до этой версии)
    await queries.save_consent(user_id, CONSENT_VERSION, _now())
    clear_all()  # шлюз согласия (`consent.has_consent`) должен открыться сразу


# --- рекламные рассылки -------------------------------------------------------------------------


async def promo_opt_out(user_id: int) -> bool:
    user = await queries.get_user(user_id)
    return bool(user and user["promo_opt_out_at"])


async def set_promo_opt_out(user_id: int, opt_out: bool) -> bool:
    """Отказ от рекламных рассылок (служебные приходят всё равно); новое значение."""
    await register(user_id)  # строки могло не быть (открыл только мини-приложение)
    await queries.set_promo_opt_out(user_id, _now() if opt_out else None)
    return opt_out


async def next_step(user_id: int) -> str | None:
    """Что показать вместо запрошенного экрана: `lang`, `consent` или None."""
    if not await has_chosen_locale(user_id):
        return "lang"
    if await needs_consent(user_id):
        return "consent"
    return None


# --- состояния статус-кнопок ----------------------------------------------------------------

# имитация администратора (режим тестирования): готовые состояния, в таблицы ничего не пишется
_SIM_BUSINESS = {
    "off": Status(State.off),
    "rights": Status(State.problem, missing=REQUIRED_RIGHTS),
    "disabled": Status(State.problem, disabled=True),
}
_SIM_PLAIN = {"off": Status(State.off), "problem": Status(State.problem)}


async def business_status(owner_id: int) -> Status:
    if simulated := (await test_state.sim_of(owner_id)).get("business"):
        return _SIM_BUSINESS[simulated]  # режим тестирования: только отображение
    connection = await queries.latest_connection(owner_id)
    if not connection:
        return Status(State.off)
    if not connection["is_enabled"]:
        return Status(State.problem, disabled=True)
    rights_json = connection.get("rights_json")
    missing = missing_rights(rights_json)
    if missing:
        return Status(State.problem, missing=missing)
    return Status(State.ok, optional=missing_optional(rights_json))


def _lacking(rights_json: str | None, names: tuple[str, ...]) -> tuple[str, ...]:
    """Права из `names`, которых нет. Нет данных о правах — не придираемся."""
    try:
        rights = json.loads(rights_json) if rights_json else {}
    except ValueError:
        rights = {}
    if not rights:
        return ()
    return tuple(name for name in names if not rights.get(name))


def missing_rights(rights_json: str | None) -> tuple[str, ...]:
    return _lacking(rights_json, REQUIRED_RIGHTS)


def missing_optional(rights_json: str | None) -> tuple[str, ...]:
    return _lacking(rights_json, OPTIONAL_RIGHTS)


async def userbot_status(owner_id: int) -> Status | None:
    if simulated := (await test_state.sim_of(owner_id)).get("userbot"):
        return _SIM_PLAIN[simulated]
    if not settings.USERBOT_CONFIGURED:
        return None
    from app.features.userbot import service as userbot

    status = (await userbot.get_status(owner_id))["status"]
    if status == "connected":
        return Status(State.ok)
    if status == "paused":  # тариф или выключатель: это не поломка
        return Status(State.off)
    if await CHECKS["userbot_session_revoked"](owner_id) or await CHECKS[
        "userbot_disconnected"
    ](owner_id):
        return Status(State.problem)
    return Status(State.off)


async def mirror_status(owner_id: int) -> Status:
    if simulated := (await test_state.sim_of(owner_id)).get("mirror"):
        return _SIM_PLAIN[simulated]
    from app.features.mirror.manager import mirror_manager
    from app.features.mirror.queries import get_mirror

    row = await get_mirror(owner_id)
    if not row or not row["is_active"]:
        return Status(State.off)
    if mirror_manager.is_running(owner_id):
        return Status(State.ok)
    return Status(State.problem)


async def refresh_business(bot, owner_id: int) -> None:
    """Живая сверка подключения с Telegram (кэш на минуту);
    результат ложится в таблицу, `business_status` читает уже её."""
    from app.features.connection import live

    row = await queries.latest_connection(owner_id)
    if row:
        await live.verify_cached(bot, row)


async def statuses(owner_id: int) -> Statuses:
    return Statuses(
        await business_status(owner_id),
        await userbot_status(owner_id),
        await mirror_status(owner_id),
    )


# --- приветствие ----------------------------------------------------------------


def part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 18:
        return "day"
    if 18 <= hour < 23:
        return "evening"
    return "night"


async def greeting_part(owner_id: int, now: datetime | None = None) -> str:
    """Время суток в часовом поясе пользователя (тот же, что в мини-приложении)."""
    offset = await get_timezone_offset(owner_id)
    moment = (now or _now()).timestamp() + offset * 60
    return part_of_day(datetime.fromtimestamp(moment, UTC).hour)
