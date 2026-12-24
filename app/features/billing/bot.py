"""Оплата Stars: проверка счёта перед оплатой и начисление после неё."""

import logging
import time
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    PreCheckoutQuery,
)

from app.features.admin import flags
from app.features.admin import tools as admin_tools
from app.features.admin.gate import ban_of
from app.features.admin.roles import is_admin, is_staff
from app.features.billing import prices, referrals, refund, service
from app.features.billing.invoice import create_link
from app.features.billing.models import Payment
from app.features.billing.start import answer_promo
from app.features.limits import queries as limit_queries
from app.platform.i18n import t
from app.platform.tasks import spawn
from app.platform.telegram.buttons import button
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.billing")
router = Router(name="billing")


async def _decline_reason(query: PreCheckoutQuery) -> str | None:
    """Ключ причины отказа или None. Быстро: Telegram ждёт ответ 10 секунд."""
    parsed = prices.parse(query.invoice_payload)
    if parsed is None:
        return "invalid"
    plan, period, owner_id = parsed
    if query.from_user.id != owner_id:
        return "owner"
    if query.currency != "XTR" or query.total_amount != prices.PRICES[(plan, period)]:
        return "price"
    if await ban_of(owner_id):
        return "banned"
    maintenance = await flags.maintenance()
    if maintenance and maintenance.active and not await is_staff(owner_id):
        return "maintenance"
    return None


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    try:
        reason = await _decline_reason(query)
    except Exception:
        logger.exception("pre_checkout: проверка не удалась")
        reason = "invalid"
    if reason is None:
        await query.answer(ok=True)
        return
    locale = await get_locale(query.from_user.id)
    await query.answer(ok=False, error_message=t(f"billing.declined.{reason}", locale))


@router.message(F.successful_payment)
async def on_paid(message: Message) -> None:
    """Начисляет тариф. Сюда платёж доходит и у замороженного, и при полном перерыве:
    `AccessMiddleware` его не отбрасывает (деньги списаны, значит тариф начислить обязаны).
    """
    payment = message.successful_payment
    parsed = prices.parse(payment.invoice_payload)
    if parsed is None or message.from_user is None:
        logger.error(
            "successful_payment с чужим payload: %s", payment.telegram_payment_charge_id
        )
        return
    plan, period, owner_id = parsed
    if payment.is_recurring and not payment.is_first_recurring:
        kind = "sub_renewal"
    elif payment.is_recurring:
        kind = "sub_first"
    else:
        kind = "one_time"
    result = await service.apply_payment(
        owner_id,
        payment.telegram_payment_charge_id,
        plan,
        period,
        payment.total_amount,
        kind,
    )
    if result is None:  # повторный апдейт: уже начислено
        return
    new_plan, expires = result
    locale = await get_locale(owner_id)
    if expires is None:
        text = t("billing.paid.unlimited", locale, plan=new_plan)
    else:
        until = datetime.fromtimestamp(expires, UTC).strftime("%d.%m.%Y")
        text = t("billing.paid", locale, plan=new_plan, until=until)
    await message.answer(text)
    spawn(
        admin_tools.payment_received(owner_id, plan, period, payment.total_amount),
        name="payment_notice",
    )


async def _current_rank(owner_id: int) -> int:
    """Ранг действующего тарифа по `owner_plans` (не `plan_of`: подмена админа не в счёт)."""
    row = await limit_queries.get_plan(owner_id)
    if row and (row["expires_at"] is None or row["expires_at"] > time.time()):
        return prices.rank(row["plan"])
    return 0


def _plan_rows(locale: str, floor: int) -> list[list[InlineKeyboardButton]]:
    """Шаг 1: тариф. Ниже действующего не продаём."""
    rows = [
        [
            button(
                t(f"menu.plan.name.{plan}", locale),
                "star",
                callback_data=f"bill:plan:{plan}",
            )
        ]
        for plan in prices.PAID_PLANS
        if prices.rank(plan) >= floor
    ]
    return [*rows, _back(locale, "m:plan")]


def _period_rows(locale: str, plan: str) -> list[list[InlineKeyboardButton]]:
    """Шаг 2: срок и цена."""
    rows = [
        [
            button(
                t(
                    "billing.btn.offer",
                    locale,
                    period=t(f"billing.period.{period}", locale),
                    stars=prices.PRICES[(plan, period)],
                ),
                "star",
                callback_data=f"bill:buy:{plan}:{period}",
            )
        ]
        for period in prices.PERIOD_DAYS
    ]
    return [*rows, _back(locale, "bill:menu")]


async def _edit_or_answer(call: CallbackQuery, text: str, rows: list) -> None:
    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except Exception:  # сообщение с медиа: подпись правится иначе, проще прислать новым
        await call.message.answer(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data == "bill:menu")
async def on_menu(call: CallbackQuery) -> None:
    locale = await get_locale(call.from_user.id)
    floor = await _current_rank(call.from_user.id)
    await _edit_or_answer(
        call, t("billing.menu.title", locale), _plan_rows(locale, floor)
    )


@router.callback_query(F.data.startswith("bill:plan:"))
async def on_plan(call: CallbackQuery) -> None:
    locale = await get_locale(call.from_user.id)
    plan = call.data.rsplit(":", 1)[1]
    if plan not in prices.PAID_PLANS:
        await call.answer(t("billing.declined.invalid", locale), show_alert=True)
        return
    if prices.rank(plan) < await _current_rank(call.from_user.id):
        await call.answer(t("billing.declined.lower", locale), show_alert=True)
        return
    text = t("billing.menu.period", locale, plan=t(f"menu.plan.name.{plan}", locale))
    await _edit_or_answer(call, text, _period_rows(locale, plan))


@router.callback_query(F.data.startswith("bill:buy:"))
async def on_buy(call: CallbackQuery) -> None:
    """Счёт: ссылка на оплату приходит кнопкой (месяц — подписка с автопродлением)."""
    locale = await get_locale(call.from_user.id)
    _, _, plan, period = call.data.split(":")
    if (plan, period) not in prices.PRICES:
        await call.answer(t("billing.declined.invalid", locale), show_alert=True)
        return
    if prices.rank(plan) < await _current_rank(call.from_user.id):
        await call.answer(t("billing.declined.lower", locale), show_alert=True)
        return
    stars = prices.PRICES[(plan, period)]
    link = await create_link(call.bot, call.from_user.id, plan, period, locale)
    pay = button(
        t("billing.btn.pay", locale, stars=stars),
        "star",
        url=link,
    )
    await call.message.answer(
        t("billing.invoice.sent", locale),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[pay]]),
    )
    await call.answer()


def _back(locale: str, to: str = "m:plan") -> list[InlineKeyboardButton]:
    return [button(t("menu.btn.back", locale), "back", callback_data=to)]


@router.message(Command("promo"), F.chat.type == "private")
async def cmd_promo(message: Message, command: CommandObject) -> None:
    if not command.args:
        locale = await get_locale(message.from_user.id)
        await message.answer(t("billing.promo.usage", locale), parse_mode="html")
        return
    await answer_promo(message, command.args)


@router.callback_query(F.data == "bill:ref")
async def on_ref(call: CallbackQuery) -> None:
    from config import settings

    locale = await get_locale(call.from_user.id)
    info = await referrals.stats(call.from_user.id)
    me = await call.bot.me()
    text = t(
        "billing.ref.title",
        locale,
        link=f"https://t.me/{me.username}?start={info['code']}",
        invited=info["invited"],
        activated=info["activated"],
        rewarded=info["rewarded"],
        days=settings.REFERRAL_REWARD_DAYS,
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[_back(locale)])
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        await call.message.answer(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data == "bill:sub")
async def on_cancel_ask(call: CallbackQuery) -> None:
    """Отключение автопродления: подтверждение вторым нажатием."""
    locale = await get_locale(call.from_user.id)
    yes = button(
        t("billing.cancel.yes", locale),
        "power_off",
        callback_data="bill:subx",
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[[yes], _back(locale)])
    try:
        await call.message.edit_text(
            t("billing.cancel.confirm", locale), reply_markup=markup
        )
    except Exception:
        await call.message.answer(
            t("billing.cancel.confirm", locale), reply_markup=markup
        )
    await call.answer()


@router.callback_query(F.data == "bill:subx")
async def on_cancel_do(call: CallbackQuery) -> None:
    locale = await get_locale(call.from_user.id)
    done = await refund.cancel_subscription(call.bot, call.from_user.id)
    key = "billing.cancel.done" if done else "billing.cancel.fail"
    await call.answer(t(key, locale), show_alert=True)


@router.message(Command("refund"), F.chat.type == "private")
async def cmd_refund(message: Message, command: CommandObject) -> None:
    """Возврат платежа: `/refund <charge_id>` (root и admin), подтверждение кнопкой."""
    if not await is_admin(message.from_user.id):
        return
    locale = await get_locale(message.from_user.id)
    payment = await Payment.get_or_none(charge_id=(command.args or "").strip())
    if payment is None:
        await message.answer(t("billing.refund.not_found", locale), parse_mode="html")
        return
    text = t(
        "billing.refund.card",
        locale,
        id=payment.id,
        user=payment.owner_id,
        plan=payment.plan,
        period=payment.period,
        amount=payment.amount,
        status=payment.status,
    )
    yes = button(
        t("billing.refund.btn", locale), "star", callback_data=f"bill:rf:{payment.id}"
    )
    await message.answer(
        text,
        parse_mode="html",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[yes]]),
    )


@router.callback_query(F.data.startswith("bill:rf:"))
async def on_refund(call: CallbackQuery) -> None:
    if not await is_admin(call.from_user.id):  # проверка на КАЖДОМ нажатии
        await call.answer()
        return
    result = await refund.refund(
        call.bot, call.from_user.id, int(call.data.split(":")[2])
    )
    locale = await get_locale(call.from_user.id)
    text = t("billing.refund.result", locale, result=result)
    await call.answer(text, show_alert=True)
