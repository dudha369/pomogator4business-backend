from tortoise import fields
from tortoise.models import Model


class OwnerPlan(Model):
    """Тариф владельца. Нет строки или срок истёк — действует free (см. service.plan_of)."""

    owner_id = fields.BigIntField(pk=True, generated=False)
    plan = fields.CharField(max_length=16)  # free | pro | max (plans.PLAN_NAMES)
    expires_at = fields.BigIntField(null=True)  # NULL — без срока
    source = fields.CharField(max_length=16, default="free")
    # free | admin | payment | referral | promo

    class Meta:
        table = "owner_plans"


class UsageCounter(Model):
    """Счётчик событий за окно (сутки по UTC). Состояния (чаты, зеркала) не хранятся:
    их считает вызывающий по своим таблицам и передаёт в `limits.check(current=…)`."""

    id = fields.IntField(pk=True)
    owner_id = fields.BigIntField()
    metric = fields.CharField(max_length=32)
    period_start = fields.BigIntField(db_index=True)  # начало окна, секунды UTC
    value = fields.IntField(default=0)

    class Meta:
        table = "usage_counters"
        unique_together = (("owner_id", "metric", "period_start"),)


class PlanFeature(Model):
    """Доступ тарифа к функции (сейчас — к модулям команд): включена ли и сколько раз
    за период. Нет строки — функция доступна без ограничений. Таблицу правит админ-панель
    (задача 30); читает `limits.modules`."""

    id = fields.IntField(pk=True)
    plan = fields.CharField(max_length=16)  # free | pro | max (plans.PLAN_ORDER)
    feature = fields.CharField(max_length=32)  # имя модуля
    enabled = fields.BooleanField(default=True)
    quota = fields.IntField(null=True)  # NULL — без ограничения числа использований
    period = fields.CharField(max_length=8, default="day")  # day | week | month

    class Meta:
        table = "plan_features"
        unique_together = (("plan", "feature"),)


class PlanLimit(Model):
    """Числовой лимит тарифа из админ-панели (задача 30). Приоритет: переопределение
    владельца > эта таблица > env > код. `value` NULL — без лимита; нет строки — берётся
    следующий источник."""

    id = fields.IntField(pk=True)
    plan = fields.CharField(max_length=16)  # free | pro | max
    metric = fields.CharField(max_length=32)  # ключ `plans.METRICS`
    value = fields.BigIntField(null=True)

    class Meta:
        table = "plan_limits"
        unique_together = (("plan", "metric"),)


class OwnerLimitOverride(Model):
    """Персональное переопределение лимита владельца; `until` (unix) — до какого времени."""

    id = fields.IntField(pk=True)
    owner_id = fields.BigIntField(db_index=True)
    metric = fields.CharField(max_length=32)
    value = fields.BigIntField(null=True)  # NULL — без лимита
    until = fields.BigIntField(null=True)
    by = fields.BigIntField()

    class Meta:
        table = "owner_limit_overrides"
        unique_together = (("owner_id", "metric"),)


class CommandOverride(Model):
    """Переопределение модуля команд для всех пользователей (задача 30): скрыть из списков,
    выключить с причиной, подменить описание, пометка. Нет строки — модуль как в коде.
    """

    module = fields.CharField(max_length=32, pk=True)
    hidden = fields.BooleanField(default=False)
    disabled = fields.BooleanField(default=False)
    reason = fields.CharField(max_length=200, null=True)
    badge = fields.CharField(max_length=8, null=True)  # new | beta
    description = fields.JSONField(
        default=dict
    )  # {"ru": "...", "en": "...", "uk": "..."}

    class Meta:
        table = "command_overrides"
