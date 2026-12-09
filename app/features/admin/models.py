"""Админ-панель: только метаданные. Содержимое переписок и vault сюда не попадает."""

from tortoise import fields
from tortoise.models import Model


class AdminUser(Model):
    """Назначенные администраторы. Root живёт только в `ADMIN_USER_IDS` и здесь не хранится."""

    user_id = fields.BigIntField(pk=True, generated=False)
    role = fields.CharField(max_length=10)  # admin | support
    added_by = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "admin_users"


class AdminAudit(Model):
    """Журнал изменяющих действий. Из интерфейса не правится и не удаляется."""

    id = fields.BigIntField(pk=True)
    actor_id = fields.BigIntField(db_index=True)
    action = fields.CharField(max_length=40)
    target_id = fields.BigIntField(null=True, db_index=True)
    details = fields.JSONField(default=dict)  # id, сроки, причины, значения флагов
    created_at = fields.DatetimeField(auto_now_add=True, db_index=True)

    class Meta:
        table = "admin_audit"


class Ban(Model):
    """Бан: источник истины. Активен, пока `lifted_at` пуст и срок не вышел."""

    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField(db_index=True)
    reason = fields.CharField(max_length=500, null=True)  # видна пользователю
    until = fields.BigIntField(null=True)  # unix-секунды; NULL — навсегда
    by = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)
    lifted_at = fields.DatetimeField(null=True)
    lifted_by = fields.BigIntField(null=True)

    class Meta:
        table = "bans"


class UserFreeze(Model):
    """Заморозка: временное ограничение команд и мини-приложения. Архив продолжает писаться,
    данные не удаляются. Источник истины; активна, пока `lifted_at` пуст и срок не вышел.
    """

    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField(db_index=True)
    reason = fields.CharField(max_length=500, null=True)  # видна пользователю
    until = fields.BigIntField()  # unix-секунды; заморозка всегда временная
    auto = fields.BooleanField(default=False)  # поставлена системой
    by = fields.BigIntField()  # 0 — система
    created_at = fields.DatetimeField(auto_now_add=True)
    lifted_at = fields.DatetimeField(null=True)
    lifted_by = fields.BigIntField(null=True)

    class Meta:
        table = "user_freezes"


class UserWarn(Model):
    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField(db_index=True)
    reason = fields.CharField(max_length=500, null=True)
    by = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "user_warnings"


class UserNote(Model):
    """Заметка администратора о пользователе (видна только администраторам)."""

    user_id = fields.BigIntField(pk=True, generated=False)
    note = fields.TextField()
    updated_by = fields.BigIntField()
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "user_notes"


class UserLabel(Model):
    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField(db_index=True)
    label = fields.CharField(
        max_length=16
    )  # vip | beta | suspicious | trusted (белый список)
    by = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "user_labels"
        unique_together = (("user_id", "label"),)


class AppFlag(Model):
    """Глобальные переключатели: перерыв, режим доступа, функции."""

    key = fields.CharField(max_length=64, pk=True)
    value = fields.JSONField(default=dict)
    updated_by = fields.BigIntField(null=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "app_flags"


class UserDaily(Model):
    """Активность по дням: основа DAU/WAU/MAU. Одна строка на человека в сутки."""

    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField()
    day = fields.DateField(db_index=True)

    class Meta:
        table = "user_daily"
        unique_together = (("user_id", "day"),)


class AdminTestState(Model):
    """Режим тестирования администратора (задача 37): подмена тарифа и имитация состояний.
    Одна строка на администратора. Только метаданные; настоящие данные не затрагиваются.
    """

    owner_id = fields.BigIntField(pk=True, generated=False)
    plan = fields.CharField(max_length=8, null=True)  # free | pro | max
    plan_until = fields.BigIntField(null=True)  # unix-секунды
    sim = fields.JSONField(
        default=dict
    )  # {"business": "off", "mirror": "problem", ...}
    sim_until = fields.BigIntField(null=True)

    class Meta:
        table = "admin_test_state"


class CommandUsageDaily(Model):
    """Популярность и ошибки команд по дням: имя команды и счётчики, без содержимого."""

    id = fields.BigIntField(pk=True)
    command = fields.CharField(max_length=48)
    day = fields.DateField(db_index=True)
    count = fields.IntField(default=0)
    errors = fields.IntField(default=0)

    class Meta:
        table = "command_usage_daily"
        unique_together = (("command", "day"),)
