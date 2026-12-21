"""Цветные кружки статуса (зелёный, жёлтый, красный) для заголовков служебных сообщений.

Основной пак бота красится в цвет текста (`needs_repainting`), поэтому цветные значки
живут в ОТДЕЛЬНОМ наборе без перекраски. Кружки рисуются кодом (Pillow), чужих файлов нет.

Запуск из папки бэкенда (BOT_TOKEN и ADMIN_USER_IDS берутся из .env):
    uv run python scripts/build_dots_pack.py            # создать набор, вписать id
    uv run python scripts/build_dots_pack.py --preview  # только картинка dots_preview.png
Id вписываются в `DOT_IDS` в `app/platform/emoji.py`; пока их там нет, заголовки идут
обычными символами 🟢🟡🔴."""

import asyncio
import io
import re
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InputSticker
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

REGISTRY_FILE = Path(__file__).parents[1] / "app/platform/emoji.py"
SIZE = 100  # статичное кастомное эмодзи: 100x100
SCALE = 8  # рисуем крупно и уменьшаем: гладкий край

# вид → (основной цвет, светлый, тёмный, запасной символ)
DOTS = {
    "ok": ((52, 199, 89), (140, 240, 160), (24, 140, 56), "🟢"),
    "warn": ((255, 204, 0), (255, 235, 130), (200, 150, 0), "🟡"),
    "fail": ((255, 59, 48), (255, 140, 130), (190, 30, 24), "🔴"),
}


def draw_dot(base, light, dark) -> bytes:
    """Круг с мягким объёмом: тёмная кромка, светлый блик слева сверху."""
    size = SIZE * SCALE
    margin = 7 * SCALE
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse(
        (margin, margin, size - margin, size - margin), fill=255
    )
    body = Image.new("RGBA", (size, size), (*dark, 255))
    inner = Image.new("L", (size, size), 0)
    pad = margin + 4 * SCALE
    ImageDraw.Draw(inner).ellipse((pad, pad, size - pad, size - pad), fill=255)
    body.paste(Image.new("RGBA", (size, size), (*base, 255)), mask=inner)
    shine = Image.new("L", (size, size), 0)
    ImageDraw.Draw(shine).ellipse(
        (size * 0.26, size * 0.2, size * 0.58, size * 0.42), fill=150
    )
    shine = shine.filter(ImageFilter.GaussianBlur(5 * SCALE))
    body.paste(Image.new("RGBA", (size, size), (*light, 255)), mask=shine)
    image.paste(body, mask=mask)
    out = io.BytesIO()
    image.resize((SIZE, SIZE), Image.LANCZOS).save(out, "WEBP", lossless=True)
    return out.getvalue()


def _sticker(kind: str) -> InputSticker:
    base, light, dark, char = DOTS[kind]
    data = draw_dot(base, light, dark)
    return InputSticker(
        sticker=BufferedInputFile(data, f"dot_{kind}.webp"),
        format="static",
        emoji_list=[char],
    )


async def _patient(call, **kwargs):
    while True:
        try:
            return await call(**kwargs)
        except TelegramRetryAfter as error:
            print(f"Лимит Telegram, продолжу через {error.retry_after} с.")
            await asyncio.sleep(error.retry_after + 1)


async def build(bot, owner_id: int) -> dict[str, str]:
    set_name = f"pomogator_dots_by_{(await bot.get_me()).username}"
    kinds = list(DOTS)
    try:
        existing = len((await bot.get_sticker_set(set_name)).stickers)
    except TelegramBadRequest:
        await _patient(
            bot.create_new_sticker_set,
            user_id=owner_id,
            name=set_name,
            title="Pomogator dots",
            stickers=[_sticker(k) for k in kinds],
            sticker_type="custom_emoji",
            needs_repainting=False,  # цвет должен остаться
        )
        existing = len(kinds)
    for kind in kinds[existing:]:
        await _patient(
            bot.add_sticker_to_set,
            user_id=owner_id,
            name=set_name,
            sticker=_sticker(kind),
        )
    stickers = (await bot.get_sticker_set(set_name)).stickers
    print(f"Набор: https://t.me/addemoji/{set_name}")
    return {k: s.custom_emoji_id for k, s in zip(kinds, stickers, strict=False)}


def patch_registry(ids: dict[str, str], path: Path = REGISTRY_FILE) -> None:
    """Вписывает id в `DOT_IDS` (строки вида `"ok": "",`)."""
    text = path.read_text(encoding="utf-8")
    for kind, emoji_id in ids.items():
        text, found = re.subn(
            rf'^(    "{kind}": )"\d*"', rf'\g<1>"{emoji_id}"', text, flags=re.M
        )
        if not found:
            print(f'Нет "{kind}" в DOT_IDS, впишите вручную: {emoji_id}')
    path.write_text(text, encoding="utf-8")


def preview(path: Path = Path("dots_preview.png")) -> None:
    sheet = Image.new("RGBA", (SIZE * 3 + 40, SIZE + 20), (255, 255, 255, 255))
    for i, (base, light, dark, _) in enumerate(DOTS.values()):
        dot = Image.open(io.BytesIO(draw_dot(base, light, dark)))
        sheet.paste(dot, (10 + i * (SIZE + 10), 10), dot)
    sheet.save(path)
    print(f"Превью: {path}")


async def main() -> None:
    if "--preview" in sys.argv:
        preview()
        return
    from config import settings

    admins = [a.strip() for a in settings.ADMIN_USER_IDS.split(",") if a.strip()]
    if not admins:
        sys.exit("Задайте ADMIN_USER_IDS в .env: это владелец набора")
    bot = Bot(token=settings.BOT_TOKEN)
    try:
        ids = await build(bot, int(admins[0]))
        print(ids)
        patch_registry(ids)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
