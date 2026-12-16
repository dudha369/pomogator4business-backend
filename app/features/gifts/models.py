"""Подарки (задача 27): разведка форм апдейтов. Содержимого нет по построению."""

from tortoise import fields
from tortoise.models import Model


class GiftEventShape(Model):
    """Форма апдейта про подарок: имена полей и безопасные признаки (bool, цены в звёздах,
    короткие перечисления вроде `origin`). Одна строка на форму, повтор увеличивает
    счётчик. Ни текста, ни имён, ни id, ни file_id."""

    id = fields.BigIntField(pk=True)
    shape_hash = fields.CharField(max_length=40, unique=True)
    update_type = fields.CharField(max_length=32)
    shape = fields.JSONField(default=dict)
    count = fields.IntField(default=1)
    first_at = fields.DatetimeField(auto_now_add=True)
    last_at = fields.DatetimeField()

    class Meta:
        table = "gift_event_shapes"
