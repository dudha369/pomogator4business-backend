"""Пометка чатов прочитанными (.readall) и избранные чаты (.fav).

.readall работает и в бизнес-чате, и в личке с ботом (/readall, .readall);
.fav — только в бизнес-чате, так как помечает текущий чат. Те же действия
доступны в мини-приложении (страница «Чаты»)."""

from app.features.chats.queries import toggle_favorite_chat
from app.features.chats.service import parse_filters, read_chats
from app.platform.telegram.context import CommandContext
from app.platform.telegram.registry import command


@command(name="readall", aliases=["прочитать"], module="readall", scope="both")
async def cmd_readall(ctx: CommandContext):
    flt = parse_filters(ctx.args)
    if flt is None:
        await ctx.hint("readall.usage")
        return

    result = await read_chats(ctx.bot, ctx.connection, flt)
    if result["matched"] == 0:
        await ctx.show(ctx.th("readall.nothing"))
    elif result["done"] == 0:
        await ctx.fail("readall.failed")
    elif result["failed"]:
        text = ctx.th(
            "readall.done_partial", done=result["done"], total=result["matched"]
        )
        await ctx.show(text)
    else:
        await ctx.show(ctx.th("readall.done", done=result["done"]))


@command(name="fav", aliases=["избранное"], module="readall")
async def cmd_fav(ctx: CommandContext):
    now_favorite = await toggle_favorite_chat(ctx.connection["owner_id"], ctx.chat_id)
    await ctx.show(ctx.th("fav.added" if now_favorite else "fav.removed"))
