"""Доступ тарифа к функции: модуль команд или `userbot`, `ai`, `archive_notices`.

    uv run python scripts/plan_feature.py show
    uv run python scripts/plan_feature.py set free story --quota 3 --period month
    uv run python scripts/plan_feature.py off free userbot
    uv run python scripts/plan_feature.py clear free story        (убрать правило = без ограничений)

Нет строки — функция доступна без ограничений. Правка видна через несколько секунд (кэш 5 с).
Новая «крутая» команда без строки доступна всем: добавьте правило этим скриптом."""

import argparse
import asyncio

from tortoise import Tortoise

from app.features.limits import queries
from app.features.limits.plans import PERIODS, PLAN_NAMES
from config import TORTOISE_ORM


async def main(args) -> None:
    await Tortoise.init(config=TORTOISE_ORM)
    try:
        if args.cmd == "set":
            await queries.set_feature(
                args.plan,
                args.feature,
                enabled=True,
                quota=args.quota,
                period=args.period,
            )
        elif args.cmd == "off":
            await queries.set_feature(args.plan, args.feature, enabled=False)
        elif args.cmd == "clear":
            print(
                "удалено"
                if await queries.delete_feature(args.plan, args.feature)
                else "не было"
            )
        for (plan, feature), rule in sorted((await queries.feature_rules()).items()):
            state = (
                "выкл"
                if not rule["enabled"]
                else (
                    "без числа"
                    if rule["quota"] is None
                    else f"{rule['quota']}/{rule['period']}"
                )
            )
            print(f"{plan:5} {feature:20} {state}")
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    for name in ("set", "off", "clear"):
        p = sub.add_parser(name)
        p.add_argument("plan", choices=PLAN_NAMES)
        p.add_argument("feature")
        if name == "set":
            p.add_argument("--quota", type=int, default=None)
            p.add_argument("--period", choices=PERIODS, default="month")
    asyncio.run(main(parser.parse_args()))
