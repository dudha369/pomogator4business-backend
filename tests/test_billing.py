"""Оплата Stars (задача 26): начисление, идемпотентность, payload, платёж не блокируется."""

import time
from types import SimpleNamespace

import pytest

from app.features.admin.middleware import AccessMiddleware
from app.features.billing import prices, service
from app.features.billing.models import BillingState, Payment
from app.features.limits import queries
from app.features.limits.service import plan_of

pytestmark = pytest.mark.usefixtures("database")

OWNER = 777
NOW = 1_800_000_000
DAY = 86400


async def test_grant_new_same_upgrade_and_no_downgrade():
    assert await service.grant(OWNER, "pro", 7, "payment", NOW) == (
        "pro",
        NOW + 7 * DAY,
    )
    # тот же тариф продлевается от текущего срока
    assert await service.grant(OWNER, "pro", 1, "payment", NOW) == (
        "pro",
        NOW + 8 * DAY,
    )
    # повышение: остаток Pro сохраняется внутри срока Max
    assert await service.grant(OWNER, "max", 1, "payment", NOW) == (
        "max",
        NOW + 9 * DAY,
    )
    # награда Pro при действующем Max продлевает Max, а не понижает
    assert await service.grant(OWNER, "pro", 3, "referral", NOW) == (
        "max",
        NOW + 12 * DAY,
    )


async def test_grant_after_expiry_starts_from_now():
    await queries.set_plan(OWNER, "pro", "payment", NOW - DAY)
    assert await service.grant(OWNER, "pro", 1, "payment", NOW) == ("pro", NOW + DAY)


async def test_grant_keeps_unlimited_plan():
    await queries.set_plan(OWNER, "max", "admin", None)
    assert await service.grant(OWNER, "pro", 5, "promo", NOW) == ("max", None)


async def test_payment_is_idempotent_by_charge_id():
    first = await service.apply_payment(
        OWNER, "ch1", "pro", "week", 15, "one_time", NOW
    )
    assert first == ("pro", NOW + 7 * DAY)
    assert (
        await service.apply_payment(OWNER, "ch1", "pro", "week", 15, "one_time", NOW)
        is None
    )
    assert await Payment.filter(charge_id="ch1").count() == 1
    assert (await queries.get_plan(OWNER))["expires_at"] == NOW + 7 * DAY


async def test_subscription_first_payment_remembers_charge():
    await service.apply_payment(OWNER, "sub1", "max", "month", 99, "sub_first", NOW)
    assert (await BillingState.get(owner_id=OWNER)).sub_charge_id == "sub1"


async def test_admin_plan_override_does_not_touch_payment(monkeypatch):
    """Настоящий тариф читается из owner_plans: виртуальный admin и подмена не мешают."""
    monkeypatch.setattr(
        "app.features.limits.plans.admin_ids", lambda: frozenset({OWNER})
    )
    await service.apply_payment(
        OWNER, "ch2", "pro", "day", 3, "one_time", int(time.time())
    )
    row = await queries.get_plan(OWNER)
    assert row["plan"] == "pro" and row["source"] == "payment"
    assert (await plan_of(OWNER))["plan"] in ("admin", "pro")


def test_payload_roundtrip_and_rejects_garbage():
    raw = prices.payload("max", "month", OWNER)
    assert prices.parse(raw) == ("max", "month", OWNER)
    for bad in ("", "p1:max:year:1", "p2:max:day:1", "p1:free:day:1", "p1:pro:day:x"):
        assert prices.parse(bad) is None


def test_prices_cover_every_paid_plan_and_period():
    for plan in prices.PAID_PLANS:
        for period in prices.PERIOD_DAYS:
            assert prices.PRICES[(plan, period)] > 0


async def test_successful_payment_passes_access_middleware():
    """Деньги списаны — апдейт не отбрасывается, даже если пользователь заморожен."""
    called = []

    async def handler(event, data):
        called.append(event)

    payment = SimpleNamespace(successful_payment=object())
    event = SimpleNamespace(message=payment)
    await AccessMiddleware()(handler, event, {})
    assert called == [event]


class _Call:
    """Минимальный CallbackQuery: данные, автор, сообщение и бот с записью вызовов."""

    def __init__(self, data: str, user_id: int = OWNER):
        from unittest.mock import AsyncMock

        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.message = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
        self.bot = SimpleNamespace(
            create_invoice_link=AsyncMock(return_value="https://t.me/$inv")
        )
        self.answer = AsyncMock()


async def test_buy_month_creates_subscription_link():
    from app.features.billing.bot import on_buy

    call = _Call("bill:buy:max:month")
    await on_buy(call)
    kwargs = call.bot.create_invoice_link.await_args.kwargs
    assert kwargs["currency"] == "XTR"
    assert kwargs["subscription_period"] == prices.SUBSCRIPTION_SECONDS
    assert kwargs["prices"][0].amount == 99
    assert prices.parse(kwargs["payload"]) == ("max", "month", OWNER)


async def test_buy_week_is_one_time_and_lower_plan_is_refused():
    from app.features.billing.bot import on_buy

    call = _Call("bill:buy:pro:week")
    await on_buy(call)
    assert call.bot.create_invoice_link.await_args.kwargs["subscription_period"] is None
    await queries.set_plan(OWNER, "max", "payment", int(time.time()) + DAY)
    refused = _Call("bill:buy:pro:day")
    await on_buy(refused)
    assert not refused.bot.create_invoice_link.called
    assert refused.answer.await_args.kwargs["show_alert"] is True


async def test_pre_checkout_checks_owner_price_and_ban():
    from app.features.billing.bot import _decline_reason

    def query(user_id=OWNER, amount=15, raw=None):
        raw = raw or prices.payload("pro", "week", OWNER)
        return SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            invoice_payload=raw,
            currency="XTR",
            total_amount=amount,
        )

    assert await _decline_reason(query()) is None
    assert await _decline_reason(query(user_id=1)) == "owner"
    assert await _decline_reason(query(amount=1)) == "price"
    assert await _decline_reason(query(raw="junk")) == "invalid"


# --- рефералы, пробная неделя, промокоды, уведомления ---------------------------------


async def _user(user_id):
    from app.features.menu.models import BotUser

    await BotUser.create(user_id=user_id, first_seen=NOW, last_seen=NOW)


async def test_referral_code_is_signed():
    from app.features.billing import referrals

    code = referrals.code_for(OWNER)
    assert referrals.parse_code(code) == OWNER
    assert referrals.parse_code(code[:-1] + "x") is None
    assert referrals.parse_code("ref_5_deadbeef") is None


async def test_referral_only_new_user_and_not_self():
    from app.features.billing import referrals
    from app.features.billing.models import Referral

    await _user(OWNER)
    code = referrals.code_for(OWNER)
    assert not await referrals.register_start(OWNER, code, True)  # самоприглашение
    assert not await referrals.register_start(1, code, False)  # не новый
    assert await referrals.register_start(1, code, True)
    assert not await referrals.register_start(1, code, True)  # повтор
    assert await Referral.filter(referrer_id=OWNER).count() == 1


async def test_referral_reward_after_hold_only_if_still_connected(connection):
    from app.features.billing import referrals
    from app.features.billing.models import Referral
    from tests.conftest import OWNER_ID

    await _user(OWNER)
    await referrals.register_start(OWNER_ID, referrals.code_for(OWNER), True)
    trial, activated = await referrals.on_connected(OWNER_ID)
    assert trial and activated
    row = await Referral.get(referred_id=OWNER_ID)
    assert await referrals.due_rewards(row.activated_at) == []  # ещё держим
    later = row.activated_at + 25 * 3600
    due = await referrals.due_rewards(later)
    assert await referrals.reward(due[0], later) == OWNER
    assert (await queries.get_plan(OWNER))["plan"] == "pro"
    assert await referrals.reward(due[0], later) is None  # повторно не платим


async def test_trial_is_given_once():
    from app.features.billing import referrals

    assert await referrals.grant_trial(OWNER, NOW)
    assert not await referrals.grant_trial(OWNER, NOW)
    assert (await queries.get_plan(OWNER))["source"] == "trial"


async def test_promo_redeem_rules():
    from app.features.billing import promo
    from app.features.billing.models import PromoCode

    await PromoCode.create(
        code="HELLO", plan="pro", days=3, uses_left=1, expires_at=None
    )
    assert await promo.redeem(OWNER, "nope") == "invalid"
    ok = await promo.redeem(OWNER, " hello ")
    assert ok[0] == "pro"
    assert await promo.redeem(OWNER, "HELLO") == "used"
    assert await promo.redeem(2, "HELLO") == "exhausted"


async def test_notice_stages_and_dedup():
    from app.features.billing import notices

    await queries.set_plan(OWNER, "pro", "payment", NOW + 2 * DAY)
    assert await notices.due(NOW) == [(OWNER, 1, "pro", NOW + 2 * DAY)]
    await notices.mark(OWNER, 1, NOW + 2 * DAY)
    assert await notices.due(NOW) == []
    assert (await notices.due(NOW + DAY + 10))[0][1] == 2
    assert (await notices.due(NOW + 3 * DAY))[0][1] == 3  # закончился, льготный срок


async def test_subscriber_gets_no_early_notice_but_gets_expiry():
    from app.features.billing import notices

    await service.apply_payment(OWNER, "s1", "pro", "month", 49, "sub_first", NOW)
    expires = NOW + 30 * DAY
    assert await notices.due(expires - 2 * DAY) == []
    assert (await notices.due(expires + 10))[0][1] == 3


async def test_retention_uses_old_plan_during_grace(monkeypatch):
    from app.features.limits.service import retention_plan_of

    await queries.set_plan(OWNER, "pro", "payment", int(time.time()) - DAY)
    assert await retention_plan_of(OWNER) == "pro"
    await queries.set_plan(OWNER, "pro", "payment", int(time.time()) - 30 * DAY)
    assert await retention_plan_of(OWNER) == "free"


async def test_userbot_and_ai_gated_by_plan_feature():
    from app.features.limits import modules

    await queries.set_feature("free", "userbot", enabled=False)
    await queries.set_feature("free", "ai", enabled=True, quota=1, period="month")
    assert not (await modules.peek(OWNER, "userbot")).allowed
    assert (await modules.use(OWNER, "ai")).allowed
    assert (await modules.use(OWNER, "ai")).state is modules.State.quota
    assert not await modules.background_allowed(OWNER, "userbot")
