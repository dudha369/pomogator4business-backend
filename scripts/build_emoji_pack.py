"""Собственный эмодзи-пак бота: значки, которых нет в основном паке. Рисуются кодом.

Запуск из папки бэкенда (BOT_TOKEN и ADMIN_USER_IDS берутся из .env):
    uv run python scripts/build_emoji_pack.py
Создаёт набор (владелец — первый id из ADMIN_USER_IDS) или дозаполняет его и печатает
строки для `REGISTRY` в `app/platform/emoji.py`."""

import asyncio
import io
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InputSticker
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings

SIZE, SCALE = 100, 8  # размер эмодзи и запас для сглаживания
STROKE = 8  # толщина линии, как у основного пака


def _line(points: list[tuple[int, int]]) -> bytes:
    """Ломаная со скруглёнными концами на прозрачном фоне, PNG 100x100."""
    image = Image.new("RGBA", (SIZE * SCALE, SIZE * SCALE))
    draw = ImageDraw.Draw(image)
    scaled = [(x * SCALE, y * SCALE) for x, y in points]
    draw.line(scaled, fill="white", width=STROKE * SCALE, joint="curve")
    radius = STROKE * SCALE // 2
    for x, y in scaled:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill="white")
    buffer = io.BytesIO()
    image.resize((SIZE, SIZE), Image.LANCZOS).save(buffer, "PNG")
    return buffer.getvalue()


# имя в реестре → (рисунок, запасной символ). Порядок менять нельзя: по нему ищутся id.
ICONS = {
    "back": (_line([(62, 18), (32, 50), (62, 82)]), "◀️"),
}


def _sticker(name: str) -> InputSticker:
    data, char = ICONS[name]
    file = BufferedInputFile(data, f"{name}.png")
    return InputSticker(sticker=file, format="static", emoji_list=[char])


async def build(bot, owner_id: int) -> list[str]:
    """Создаёт набор или добавляет недостающее; возвращает строки реестра."""
    set_name = f"pomogator_ui_by_{(await bot.get_me()).username}"
    names = list(ICONS)
    try:
        existing = len((await bot.get_sticker_set(set_name)).stickers)
    except TelegramBadRequest:
        await bot.create_new_sticker_set(
            user_id=owner_id,
            name=set_name,
            title="Pomogator UI",
            stickers=[_sticker(n) for n in names[:50]],
            sticker_type="custom_emoji",
            needs_repainting=True,  # красится в цвет текста, как основной пак
        )
        existing = len(names[:50])
    for name in names[existing:]:
        await bot.add_sticker_to_set(
            user_id=owner_id, name=set_name, sticker=_sticker(name)
        )
    stickers = (await bot.get_sticker_set(set_name)).stickers
    print(f"Набор: https://t.me/addemoji/{set_name}")
    return [
        f'    "{name}": Emoji("{sticker.custom_emoji_id}", "{ICONS[name][1]}"),'
        for name, sticker in zip(names, stickers, strict=False)
    ]


async def main() -> None:
    admins = [a.strip() for a in settings.ADMIN_USER_IDS.split(",") if a.strip()]
    if not admins:
        sys.exit("Задайте ADMIN_USER_IDS в .env: это владелец набора")
    bot = Bot(token=settings.BOT_TOKEN)
    try:
        print(*await build(bot, int(admins[0])), sep="\n")
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
