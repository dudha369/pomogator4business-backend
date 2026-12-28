from tortoise import fields
from tortoise.models import Model


class WebLogin(Model):
    """Запрос входа из браузера. Пока `user_id` пуст — ждёт подтверждения в боте."""

    id = fields.IntField(pk=True)
    link_hash = fields.CharField(max_length=64, unique=True)  # токен из ссылки на бота
    poll_hash = fields.CharField(max_length=64, unique=True)  # секрет только браузера
    code = fields.CharField(max_length=4)  # сверяется на сайте и в боте
    user_agent = fields.CharField(max_length=200)
    user_id = fields.BigIntField(null=True)
    expires_at = fields.BigIntField()

    class Meta:
        table = "web_logins"


class WebSession(Model):
    id = fields.IntField(pk=True)
    token_hash = fields.CharField(max_length=64, unique=True)
    user_id = fields.BigIntField(index=True)
    user_agent = fields.CharField(max_length=200)
    created_at = fields.BigIntField()
    last_used = fields.BigIntField()
    expires_at = fields.BigIntField()

    class Meta:
        table = "web_sessions"
