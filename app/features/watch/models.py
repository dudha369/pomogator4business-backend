from tortoise import fields
from tortoise.models import Model


class WatchedPerson(Model):
    """Человек, за профилем которого следит владелец. `state` — последний снимок профиля
    (чужие данные: шифруется vault)."""

    id = fields.IntField(pk=True)
    owner_id = fields.BigIntField()
    user_id = fields.BigIntField()
    stories = fields.BooleanField(default=False)  # присылать истории (только юзербот)
    state = fields.JSONField(null=True)
    enc_ver = fields.SmallIntField(null=True)
    last_story_id = fields.IntField(default=0)
    next_check_at = fields.BigIntField(default=0)
    checked_at = fields.BigIntField(null=True)
    created_at = fields.BigIntField()
    # итог последней попытки проверки (показываем владельцу): коды, без данных профиля
    attempted_at = fields.BigIntField(null=True)
    source = fields.CharField(max_length=8, null=True)  # bot | userbot
    missed = fields.CharField(max_length=64, null=True)  # profile,gifts,music
    error = fields.CharField(max_length=128, null=True)  # None — проверка удалась
    fails = fields.SmallIntField(default=0)
    paused = fields.BooleanField(default=False)

    class Meta:
        table = "watched_people"
        unique_together = (("owner_id", "user_id"),)


class WatchPhoto(Model):
    """Миниатюра аватарки, снятая при обнаружении: после удаления фото его `file_id`
    протухает (`FILE_REFERENCE_EXPIRED`). Шифруется vault."""

    id = fields.IntField(pk=True)
    owner_id = fields.BigIntField()
    user_id = fields.BigIntField()
    unique_id = fields.CharField(max_length=64)
    data = fields.BinaryField(null=True)
    enc_ver = fields.SmallIntField(null=True)

    class Meta:
        table = "watch_photos"
        unique_together = (("owner_id", "user_id", "unique_id"),)


class ProfileChange(Model):
    id = fields.IntField(pk=True)
    owner_id = fields.BigIntField()
    user_id = fields.BigIntField()
    data = fields.JSONField(null=True)  # {"field","old","new"}, шифруется
    enc_ver = fields.SmallIntField(null=True)
    ts = fields.BigIntField(index=True)

    class Meta:
        table = "profile_changes"
        indexes = (("owner_id", "user_id"),)


class KeywordConfig(Model):
    """Ключевые слова владельца и область поиска: все группы и каналы, кроме `exclude`,
    или только `include`."""

    owner_id = fields.BigIntField(pk=True, generated=False)
    data = fields.JSONField()

    class Meta:
        table = "keyword_configs"
