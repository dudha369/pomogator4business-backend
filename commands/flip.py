import asyncio
import random

from app.platform.emoji import E
from app.platform.telegram.context import CommandContext
from app.platform.telegram.registry import command


@command(name="flip", module="flip")
async def cmd_flip(ctx: CommandContext):
    await ctx.edit_command_message(
        E.coin_toss.html,
        parse_mode="HTML",
    )

    await asyncio.sleep(1.5)

    side = random.choice(("flip.heads", "flip.tails"))
    await ctx.show(ctx.th("flip.result", side=ctx.t(side)))
