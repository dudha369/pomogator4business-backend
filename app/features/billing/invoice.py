"""Ссылка на счёт Stars: общая для бота и мини-приложения."""

from aiogram.types import LabeledPrice

from app.features.billing import prices
from app.platform.i18n import t


async def create_link(bot, owner_id: int, plan: str, period: str, locale: str) -> str:
    """Месяц — подписка с автопродлением (`subscription_period`), день и неделя — разово."""
    name = t(f"menu.plan.name.{plan}", locale)
    return await bot.create_invoice_link(
        title=t("billing.invoice.title", locale, plan=name),
        description=t(
            "billing.invoice.desc",
            locale,
            plan=name,
            period=t(f"billing.period.{period}", locale),
        ),
        payload=prices.payload(plan, period, owner_id),
        currency="XTR",
        prices=[LabeledPrice(label=name, amount=prices.PRICES[(plan, period)])],
        subscription_period=prices.SUBSCRIPTION_SECONDS if period == "month" else None,
    )
