from tortoise import fields
from tortoise.models import Model


class Broadcast(Model):
    """Рассылка (задача 31). Содержимое пишет администратор (не переписка пользователей),
    поэтому vault не нужен; список получателей — `broadcast_deliveries`."""

    id = fields.BigIntField(pk=True)
    title = fields.CharField(max_length=80, default="")  # служебное название для списка
    format = fields.CharField(max_length=8)  # classic | rich
    body = fields.JSONField(default=dict)  # см. content.py
    buttons = fields.JSONField(default=list)  # строки кнопок, см. content.py
    segment = fields.JSONField(default=dict)  # см. segments.py
    # draft | scheduled | running | paused | done | cancelled
    status = fields.CharField(max_length=10, default="draft", db_index=True)
    dry_run = fields.BooleanField(default=False)  # прогон полного пути на одного себя
    total = fields.IntField(default=0)
    sent = fields.IntField(default=0)
    blocked = fields.IntField(default=0)
    failed = fields.IntField(default=0)
    skipped = fields.IntField(default=0)
    rich_fallback = fields.IntField(default=0)  # Rich не принят Telegram, ушло обычным
    clicks = fields.JSONField(
        default=dict
    )  # итоги нажатий {"0": n}, когда строки очищены
    pause_reason = fields.CharField(max_length=120, null=True)
    created_by = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)
    scheduled_at = fields.BigIntField(null=True)  # unix-секунды; NULL — сразу
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)

    class Meta:
        table = "broadcasts"


class BroadcastDelivery(Model):
    """Один получатель. Строки живут `BROADCAST_DELIVERY_RETENTION_DAYS` суток.
    Статусы: pending | sending | sent | blocked | failed | skipped."""

    id = fields.BigIntField(pk=True)
    broadcast_id = fields.BigIntField()
    user_id = fields.BigIntField()
    status = fields.CharField(max_length=8, default="pending")
    error = fields.CharField(max_length=80, null=True)
    claimed_at = fields.DatetimeField(
        null=True
    )  # когда воркер взял строку (для зависших)
    sent_at = fields.DatetimeField(null=True)

    class Meta:
        table = "broadcast_deliveries"
        unique_together = (("broadcast_id", "user_id"),)
        indexes = (("broadcast_id", "status"),)


class BroadcastClick(Model):
    """Нажатие callback-кнопки рассылки: один человек — одна кнопка — одна строка."""

    id = fields.BigIntField(pk=True)
    broadcast_id = fields.BigIntField()
    btn = fields.SmallIntField()  # сквозной номер кнопки в `buttons`
    user_id = fields.BigIntField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "broadcast_clicks"
        unique_together = (("broadcast_id", "btn", "user_id"),)
