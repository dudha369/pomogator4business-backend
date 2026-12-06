"""Начисление тарифа. Без aiogram.

Модель аддитивная: срок = max(сейчас, текущий срок) + дни. Покупка, продление подписки,
награда и промокод идут одним путём (`grant`); `subscription_expiration_date` Telegram
не используется как срок, иначе бонусные дни терялись бы при продлении. Запись тарифа —
только `limits.queries.set_plan`. Настоящий тариф читаем из `owner_plans`, а не из
`plan_of`: виртуальный `admin` и подмена тарифа (задача 37) на платежи не влияют."""

import time

from tortoise.exceptions import IntegrityError
from tortoise.transactions import in_transaction

from app.features.billing.models import BillingState, Payment
from app.features.billing.prices import PERIOD_DAYS, rank
from app.features.limits import queries

DAY = 86400


async def grant(
    owner_id: int, plan: str, days: int, source: str, now: int | None = None
) -> tuple[str, int | None]:
    """Добавляет `days` дней. Возвращает (тариф, срок); срок None — тариф без срока.

    - нет действующего тарифа: `plan` на `days` дней;
    - тот же тариф: срок продлевается;
    - повышение (Pro → Max): остаток старого срока переходит в дни нового 1:1;
    - более низкий тариф при действующем высоком: продлевается высокий (награда и
      промокод не должны понижать);
    - действующий тариф без срока не трогаем."""
    now = int(time.time()) if now is None else now
    row = await queries.get_plan(owner_id)
    active = row and (row["expires_at"] is None or row["expires_at"] > now)
    if not active:
        new_plan, base = plan, now
    elif row["expires_at"] is None:
        if rank(row["plan"]) >= rank(plan):
            return row["plan"], None
        new_plan, base = plan, now
    elif rank(plan) > rank(row["plan"]):
        new_plan, base = plan, row["expires_at"]  # остаток старого срока сохраняется
    else:
        new_plan, base = row["plan"], row["expires_at"]
    expires = base + days * DAY
    await queries.set_plan(owner_id, new_plan, source, expires)
    return new_plan, expires


async def apply_payment(
    owner_id: int,
    charge_id: str,
    plan: str,
    period: str,
    amount: int,
    kind: str,
    now: int | None = None,
) -> tuple[str, int | None] | None:
    """Платёж и начисление одной транзакцией. Повторный `charge_id` → None, ничего не
    меняется (идемпотентность: Telegram может прислать апдейт повторно)."""
    now = int(time.time()) if now is None else now
    days = PERIOD_DAYS[period]
    try:
        async with in_transaction():
            await Payment.create(
                charge_id=charge_id,
                owner_id=owner_id,
                plan=plan,
                period=period,
                days=days,
                amount=amount,
                kind=kind,
                created_at=now,
            )
            result = await grant(owner_id, plan, days, "payment", now)
            if kind == "sub_first":
                await BillingState.update_or_create(
                    owner_id=owner_id, defaults={"sub_charge_id": charge_id}
                )
    except IntegrityError:
        return None
    return result
