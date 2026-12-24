import random

from app.platform.telegram.context import CommandContext
from app.platform.telegram.registry import command

_ANSWER_COUNT = 12


@command(name="8ball", module="eightball")
async def cmd_8ball(ctx: CommandContext):
    args = ctx.args.strip()

    if not args:
        await ctx.hint("eightball.usage")
        return

    index = random.randint(1, _ANSWER_COUNT)
    answer = ctx.t(f"eightball.answer_{index}")
    await ctx.show(ctx.th("eightball.result", question=args, answer=answer))
