from tortoise import fields
from tortoise.models import Model


class Payment(Model):
    """Платёж Stars. `charge_id` уникален: повторный апдейт Telegram ничего не начисляет."""

    id = fields.IntField(pk=True)
    charge_id = fields.CharField(max_length=128, unique=True)
    owner_id = fields.BigIntField(db_index=True)
    plan = fields.CharField(max_length=16)  # pro | max
    period = fields.CharField(max_length=8)  # day | week | month
    days = fields.IntField()
    amount = fields.IntField()  # Stars
    kind = fields.CharField(max_length=16)  # one_time | sub_first | sub_renewal
    status = fields.CharField(max_length=16, default="paid")  # paid | refunded
    created_at = fields.BigIntField()

    class Meta:
        table = "payments"


class BillingState(Model):
    """Состояние оплаты владельца: подписка, пробная неделя, этап предупреждения о конце."""

    owner_id = fields.BigIntField(pk=True, generated=False)
    sub_charge_id = fields.CharField(
        max_length=128, null=True
    )  # первый платёж подписки
    trial_at = fields.BigIntField(null=True)  # когда выдана пробная неделя (один раз)
    notice_for = fields.BigIntField(
        null=True
    )  # `expires_at`, для которого слали предупреждения
    notice_stage = fields.SmallIntField(
        default=0
    )  # 0 нет, 1 за 3 дня, 2 за 1 день, 3 окончание

    class Meta:
        table = "billing_state"


class PromoCode(Model):
    code = fields.CharField(max_length=32, pk=True)
    plan = fields.CharField(max_length=16)
    days = fields.IntField()
    uses_left = fields.IntField()
    expires_at = fields.BigIntField(null=True)

    class Meta:
        table = "promo_codes"


class PromoRedemption(Model):
    id = fields.IntField(pk=True)
    code = fields.CharField(max_length=32)
    owner_id = fields.BigIntField()
    created_at = fields.BigIntField()

    class Meta:
        table = "promo_redemptions"
        unique_together = (("code", "owner_id"),)


class Referral(Model):
    """Приглашение: одна строка на приглашённого (`referred_id` уникален)."""

    referred_id = fields.BigIntField(pk=True, generated=False)
    referrer_id = fields.BigIntField(db_index=True)
    created_at = fields.BigIntField()
    activated_at = fields.BigIntField(null=True)  # первое включённое бизнес-подключение
    rewarded_at = fields.BigIntField(null=True)

    class Meta:
        table = "referrals"
