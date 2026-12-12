"""Проверяет на живом Telegram, где работают премиум-эмодзи и иконки кнопок.

Запуск из папки бэкенда:
    uv run python scripts/probe_emoji.py
        -- только ваша личка с ботом (первый id из ADMIN_USER_IDS)
    uv run python scripts/probe_emoji.py 123456789
        -- ещё и бизнес-чат с этим собеседником (он писал вам за последние 24 часа;
           подключение берётся из БД по .env, только чтение)
Для каждой пробы печатает: принял ли Telegram и что осталось в отправленном
сообщении (вырезал ли он эмодзи или иконку молча)."""

import asyncio
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichMessage,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from tortoise import Tortoise

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import TORTOISE_ORM, settings
from db.models.connection import get_connection_by_owner

EMOJI_ID = "5258389041006518073"  # «архив» из уведомлений
TAG = f'<tg-emoji emoji-id="{EMOJI_ID}">🗂</tg-emoji>'
# Подписи-«пустышки» для кнопок из одной иконки (клетки игровых полей)
BLANKS = {
    "space": " ",
    "zero-width": "\u200b",
    "invisible-separator": "\u2063",
    "hangul-filler": "\u3164",
}


def _inline(text: str) -> InlineKeyboardMarkup:
    button = InlineKeyboardButton(
        text=text,
        url="https://t.me/telegram",
        icon_custom_emoji_id=EMOJI_ID,
        style="primary",
    )
    return InlineKeyboardMarkup(inline_keyboard=[[button]])


def describe(message) -> str:
    """Что реально сохранилось в отправленном сообщении."""
    entities = [e.type for e in message.entities or []]
    parts = []
    if message.text:
        parts.append(f"эмодзи в тексте: {'custom_emoji' in entities}")
    if message.rich_message:
        parts.append(f"эмодзи в Rich: {EMOJI_ID in message.model_dump_json()}")
    if isinstance(message.reply_markup, InlineKeyboardMarkup):
        button = message.reply_markup.inline_keyboard[0][0]
        parts.append(f"иконка: {bool(button.icon_custom_emoji_id)}")
        parts.append(f"стиль: {button.style}")
    return ", ".join(parts) or "отправлено (проверьте глазами)"


async def attempt(label: str, request) -> None:
    try:
        print(f"  {label}: {describe(await request)}")
    except TelegramAPIError as error:
        print(f"  {label}: ОШИБКА {error.message}")


async def probe(bot, chat_id: int, business: str | None = None) -> None:
    send = {"chat_id": chat_id, "business_connection_id": business}
    await attempt("текст", bot.send_message(text=f"{TAG} проба текста", **send))
    await attempt(
        "inline-кнопка",
        bot.send_message(text="проба кнопки", reply_markup=_inline("Кнопка"), **send),
    )
    for name, blank in BLANKS.items():
        await attempt(
            f"кнопка без подписи ({name})",
            bot.send_message(
                text=f"проба: {name}", reply_markup=_inline(blank), **send
            ),
        )
    await attempt(
        "Rich",
        bot.send_rich_message(
            rich_message=InputRichMessage(html=f"<p>{TAG} проба Rich</p>"), **send
        ),
    )


async def probe_reply_keyboard(bot, chat_id: int) -> None:
    button = KeyboardButton(
        text="Проба reply", icon_custom_emoji_id=EMOJI_ID, style="success"
    )
    markup = ReplyKeyboardMarkup(keyboard=[[button]], resize_keyboard=True)
    await attempt(
        "reply-клавиатура",
        bot.send_message(chat_id, "проба reply (нажмите кнопку)", reply_markup=markup),
    )
    prompt = "  Посмотрите на кнопку в Telegram и нажмите Enter, чтобы убрать её…"
    await asyncio.to_thread(input, prompt)
    await bot.send_message(chat_id, "убрано", reply_markup=ReplyKeyboardRemove())


async def business_connection_of(owner_id: int) -> str | None:
    await Tortoise.init(config=TORTOISE_ORM)
    try:
        row = await get_connection_by_owner(owner_id)
        return row["connection_id"] if row else None
    finally:
        await Tortoise.close_connections()


async def main(args: list[str]) -> None:
    admins = [a.strip() for a in settings.ADMIN_USER_IDS.split(",") if a.strip()]
    if not admins:
        sys.exit("Задайте ADMIN_USER_IDS в .env: это чат для пробы")
    owner = int(admins[0])
    bot = Bot(token=settings.BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    try:
        print("Личка с ботом:")
        await probe(bot, owner)
        await probe_reply_keyboard(bot, owner)
        if args:
            connection = await business_connection_of(owner)
            if connection is None:
                sys.exit("Бизнес-подключение в БД не найдено")
            print("Бизнес-чат:")
            await probe(bot, int(args[0]), connection)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
