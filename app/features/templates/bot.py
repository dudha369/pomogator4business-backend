"""Шаблоны быстрых ответов: `.t имя` заменяет команду текстом шаблона.

Подстановки: {name}/{first_name} — имя собеседника, {full_name} — имя и фамилия.
Шаблоны создаются в мини-приложении. `.t` без аргумента показывает список
(только владельцу в личку — собеседник его не увидит)."""

from html import escape

from app.features.autoresponder.service import render
from app.features.templates.service import get_template, list_templates
from app.platform.telegram.context import CommandContext
from app.platform.telegram.registry import command


@command(name="tpl", aliases=["t", "шаблон"], module="templates")
async def cmd_template(ctx: CommandContext):
    owner_id = ctx.connection["owner_id"]
    name = ctx.args.strip().lower()

    if not name:
        templates = await list_templates(owner_id)
        if not templates:
            await ctx.note(ctx.th("tpl.empty"))
        else:
            names = "\n".join(
                f"• <code>{escape(tpl['name'], quote=False)}</code>"
                for tpl in templates
            )
            await ctx.note(f"{ctx.th('tpl.list')}\n{names}")
        return

    text = await get_template(owner_id, name)
    if text is None:
        await ctx.fail("tpl.not_found", name=name)
        return

    # владелец пишет в чат с собеседником: message.chat — это собеседник
    await ctx.edit_command_message(render(text, ctx.message.chat), parse_mode=None)
