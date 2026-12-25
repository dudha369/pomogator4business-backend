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

    class Meta:
        table = "watched_people"
        unique_together = (("owner_id", "user_id"),)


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
