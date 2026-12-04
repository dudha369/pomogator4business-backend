"""Безопасность: только метаданные. Содержимое переписок сюда не попадает ни в каком виде."""

from tortoise import fields
from tortoise.models import Model


class SecurityEvent(Model):
    """Сигнал подозрительной активности. Строка = вид сигнала за один сброс буфера
    (`details.count` — сколько раз); вес уже умножен на число повторов с потолком."""

    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField()
    kind = fields.CharField(max_length=24)
    weight = fields.FloatField()
    details = fields.JSONField(default=dict)  # только счётчики
    created_at = fields.DatetimeField(auto_now_add=True, db_index=True)

    class Meta:
        table = "security_events"
        indexes = (("user_id", "created_at"),)


class SecurityComplaint(Model):
    """Жалоба администраторам. Нужна, чтобы не дублировать жалобы и чтобы автозаморозка
    случалась только ПОСЛЕ жалобы, а не вместо неё."""

    id = fields.BigIntField(pk=True)
    user_id = fields.BigIntField(db_index=True)
    score = fields.FloatField()
    # open | ignored | frozen | banned | trusted
    status = fields.CharField(max_length=10, default="open")
    events = fields.JSONField(
        default=list
    )  # снимок [{kind, count, weight}] для сообщения
    created_at = fields.DatetimeField(auto_now_add=True)
    resolved_by = fields.BigIntField(null=True)
    resolved_at = fields.DatetimeField(null=True)

    class Meta:
        table = "security_complaints"
