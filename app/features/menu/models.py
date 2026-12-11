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
    banned = fields.BooleanField(
        default=False
    )  # флаг для фильтров; истина — таблица `bans`
    # публичные данные профиля (для поиска в админ-панели); обновляются при активности
    username = fields.CharField(
        max_length=32, null=True, db_index=True
    )  # в нижнем регистре
    name = fields.CharField(max_length=64, null=True)
    consent_version = fields.SmallIntField(null=True)
    consent_at = fields.DatetimeField(null=True)
    # постоянная reply-клавиатура внизу чата (необязательная настройка, по умолчанию выключена)
    reply_kb = fields.BooleanField(default=False)
    # бот заблокирован пользователем (403 при отправке или `my_chat_member`): в рассылки не
    # попадает, пока человек снова не напишет боту (задача 31)
    bot_blocked_at = fields.DatetimeField(null=True)
    # отказ от РЕКЛАМНЫХ рассылок (задача 42б): служебные приходят всё равно; NULL — получает
    promo_opt_out_at = fields.DatetimeField(null=True)

    class Meta:
        table = "bot_users"


class BotAsset(Model):
    """Кэш `file_id` медиа экранов меню: `file_id` привязан к боту, поэтому ключ включает
    `bot_id` (у зеркал свой). `version` — отпечаток содержимого файла: заменили файл —
    загрузится заново."""

    id = fields.IntField(pk=True)
    bot_id = fields.BigIntField()
    key = fields.CharField(max_length=32)
    version = fields.CharField(max_length=16)
    kind = fields.CharField(max_length=10)  # animation | photo
    file_id = fields.CharField(max_length=255)

    class Meta:
        table = "bot_assets"
        unique_together = (("bot_id", "key", "version"),)
