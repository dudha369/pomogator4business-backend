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
    label = fields.CharField(max_length=16)  # vip | beta | suspicious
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
