"""Создать промокод: uv run python scripts/create_promo.py HELLO pro 7 --uses 100 --days-valid 30

Код хранится в верхнем регистре; применяется `/promo КОД` или ссылкой `?start=promo_КОД`.
"""

import argparse
import asyncio
import time

from tortoise import Tortoise

from app.features.billing.models import PromoCode
from config import TORTOISE_ORM


async def main(args) -> None:
    await Tortoise.init(config=TORTOISE_ORM)
    try:
        expires = (
            int(time.time()) + args.days_valid * 86400 if args.days_valid else None
        )
        await PromoCode.update_or_create(
            code=args.code.upper(),
            defaults={
                "plan": args.plan,
                "days": args.days,
                "uses_left": args.uses,
                "expires_at": expires,
            },
        )
        print(
            f"{args.code.upper()}: {args.plan} на {args.days} дн., использований {args.uses}"
        )
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("code")
    parser.add_argument("plan", choices=("pro", "max"))
    parser.add_argument("days", type=int)
    parser.add_argument("--uses", type=int, default=1)
    parser.add_argument(
        "--days-valid", type=int, default=0, help="срок действия кода, 0 — без срока"
    )
    asyncio.run(main(parser.parse_args()))
