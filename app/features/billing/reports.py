"""Чтение платежей для админ-панели (задача 30). Без aiogram; только метаданные."""

from tortoise.functions import Count, Sum

from app.features.billing.models import Payment

COLUMNS = (
    "id",
    "charge_id",
    "owner_id",
    "plan",
    "period",
    "days",
    "amount",
    "kind",
    "status",
    "created_at",
)


async def payments(
    *,
    owner_id: int | None = None,
    charge_id: str | None = None,
    status: str | None = None,
    plan: str | None = None,
    offset: int = 0,
    limit: int = 30,
) -> list[dict]:
    query = Payment.all()
    if owner_id is not None:
        query = query.filter(owner_id=owner_id)
    if charge_id:
        query = query.filter(charge_id=charge_id.strip())
    if status:
        query = query.filter(status=status)
    if plan:
        query = query.filter(plan=plan)
    return (
        await query.order_by("-created_at").offset(offset).limit(limit).values(*COLUMNS)
    )


async def summary(since: int) -> dict:
    """Stars, возвраты и число платежей по тарифам и периодам с момента `since`."""
    rows = (
        await Payment.filter(created_at__gte=since)
        .group_by("plan", "period", "status")
        .annotate(n=Count("id"), stars=Sum("amount"))
        .values("plan", "period", "status", "n", "stars")
    )
    paid = sum(r["stars"] or 0 for r in rows if r["status"] == "paid")
    refunded = sum(r["stars"] or 0 for r in rows if r["status"] == "refunded")
    return {
        "stars_paid": paid,
        "stars_refunded": refunded,
        "count_paid": sum(r["n"] for r in rows if r["status"] == "paid"),
        "count_refunded": sum(r["n"] for r in rows if r["status"] == "refunded"),
        "by_plan": [
            {k: r[k] for k in ("plan", "period", "status", "n")}
            | {"stars": r["stars"] or 0}
            for r in rows
        ],
    }
