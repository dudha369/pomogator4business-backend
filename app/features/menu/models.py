from tortoise import fields
from tortoise.models import Model


class BotUser(Model):
    """Реестр людей, писавших боту или подключивших его (без содержимого переписок).

    Язык не дублируем: источник правды — `user_locale`, его читает и мини-приложение."""

    user_id = fields.BigIntField(pk=True, generated=False)
    first_seen = fields.DatetimeField(auto_now_add=True)
    last_seen = fields.DatetimeField()
    # метка из `/start src_<метка>`; пишется один раз при создании строки
    source = fields.CharField(max_length=64, null=True)
    # первый сырой аргумент `/start` (для `ref_<код>` в задаче 26)
    start_arg = fields.CharField(max_length=64, null=True)
    banned = fields.BooleanField(default=False)  # логика бана — задача 29
    consent_version = fields.SmallIntField(null=True)
    consent_at = fields.DatetimeField(null=True)

    class Meta:
        table = "bot_users"
