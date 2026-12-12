"""Скачивает эмодзи-паки и собирает листы-превью с номерами для подбора `custom_emoji_id`.

Запуск из папки бэкенда (BOT_TOKEN берётся из .env; нужен ffmpeg для WebM):
    uv run python scripts/export_emoji_pack.py
    uv run python scripts/export_emoji_pack.py tgmacicons https://t.me/addemoji/OtherPack
Результат в `assets/emoji/` (в git не попадает): оригиналы, `<пак>_sheet_NN.png`,
`emoji.csv` (пак, номер, id, символ) и `existing_ids.csv` (какие id из кода где лежат)."""

import asyncio
import csv
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.features.gifts import lottie
from config import settings

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PACK = "tgmacicons"
OUT_DIR = ROOT / "assets" / "emoji"
CODE_DIRS = ("app", "commands")

COLUMNS, ROWS = 8, 8
CELL_W, CELL_H, ICON = 140, 160, 100
BACKGROUND = (128, 135, 144)  # серый: видны и белые, и чёрные иконки

_TAG_ID = re.compile(r"emoji-id=\\?[\"'](\d+)")


def set_name(value: str) -> str:
    """Имя набора из имени или ссылки t.me/addemoji/<имя>."""
    return value.rstrip("/").rsplit("/", 1)[-1]


def code_ids(root: Path = ROOT) -> list[str]:
    """custom_emoji_id, уже зашитые в тегах `<tg-emoji>` в коде."""
    found = set()
    for directory in CODE_DIRS:
        for path in (root / directory).rglob("*.py"):
            found.update(_TAG_ID.findall(path.read_text(encoding="utf-8")))
    return sorted(found)


def most_opaque(frames: list[Image.Image]) -> Image.Image | None:
    """Самый «заполненный» кадр: у анимаций первый кадр часто пустой."""

    def weight(image):
        return sum(a * n for a, n in enumerate(image.getchannel("A").histogram()))

    return max(frames, key=weight, default=None)


def _webm_frames(data: bytes) -> list[Image.Image]:
    if not shutil.which("ffmpeg"):
        return []
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "in.webm"
        source.write_bytes(data)
        # libvpx-vp9 обязателен: встроенный декодер ffmpeg теряет альфа-канал
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-c:v", "libvpx-vp9",
             "-i", str(source), str(Path(tmp) / "f%04d.png")],
            check=False,
        )  # fmt: skip
        frames = sorted(Path(tmp).glob("f*.png"))[::5]
        return [Image.open(p).convert("RGBA") for p in frames]


def render(data: bytes, extension: str) -> Image.Image | None:
    """Один наглядный RGBA-кадр стикера или None, если не читается."""
    if extension == "tgs":
        clip = lottie.load(data)
        if clip is None:
            return None
        times = (clip.seconds * part / 8 for part in range(8))
        return most_opaque([clip.frame_at(t, ICON) for t in times])
    if extension == "webm":
        return most_opaque(_webm_frames(data))
    try:
        return Image.open(io.BytesIO(data)).convert("RGBA")
    except OSError:
        return None


def repaint(image: Image.Image) -> Image.Image:
    """Адаптивные эмодзи Telegram красит в цвет текста; на листе делаем белыми."""
    white = Image.new("RGBA", image.size, "white")
    white.putalpha(image.getchannel("A"))
    return white


def sheets(cells: list[tuple[int, Image.Image | None]], title: str):
    """Страницы COLUMNS x ROWS: картинка и её номер под ней."""
    font = ImageFont.load_default(size=22)
    per_page = COLUMNS * ROWS
    for start in range(0, len(cells), per_page):
        page = cells[start : start + per_page]
        rows = (len(page) + COLUMNS - 1) // COLUMNS
        sheet = Image.new("RGB", (COLUMNS * CELL_W, rows * CELL_H + 40), BACKGROUND)
        draw = ImageDraw.Draw(sheet)
        draw.text((12, 8), f"{title}  #{page[0][0]}-{page[-1][0]}", "white", font)
        for i, (number, image) in enumerate(page):
            x = (i % COLUMNS) * CELL_W
            y = (i // COLUMNS) * CELL_H + 40
            if image is None:
                draw.text((x + 62, y + 45), "?", "white", font)
            else:
                image = image.resize((ICON, ICON))
                sheet.paste(image, (x + (CELL_W - ICON) // 2, y + 10), image)
            draw.text((x + CELL_W // 2, y + 135), str(number), "white", font, "mm")
        yield sheet


def _extension(sticker) -> str:
    if sticker.is_animated:
        return "tgs"
    return "webm" if sticker.is_video else "webp"


async def export_pack(bot, name: str, out_dir: Path) -> list[dict]:
    """Скачивает набор, пишет оригиналы и листы. Возвращает строки для emoji.csv."""
    pack = await bot.get_sticker_set(name)
    folder = out_dir / name
    folder.mkdir(parents=True, exist_ok=True)
    rows, cells = [], []
    for number, sticker in enumerate(pack.stickers, start=1):
        extension = _extension(sticker)
        data = (await bot.download(sticker)).read()
        file = folder / f"{number:03d}_{sticker.custom_emoji_id}.{extension}"
        file.write_bytes(data)
        image = await asyncio.to_thread(render, data, extension)
        if image and sticker.needs_repainting:
            image = repaint(image)
        cells.append((number, image))
        rows.append(
            {
                "set": name,
                "number": number,
                "custom_emoji_id": sticker.custom_emoji_id,
                "char": sticker.emoji,
                "format": extension,
                "needs_repainting": bool(sticker.needs_repainting),
            }
        )
    for index, sheet in enumerate(sheets(cells, name), start=1):
        sheet.save(out_dir / f"{name}_sheet_{index:02d}.png")
    print(f"{name}: {len(rows)} эмодзи")
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    # utf-8-sig: Excel на Windows иначе портит эмодзи
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


async def lookup_existing(bot, ids: list[str], rows: list[dict]) -> list[dict]:
    """Для каждого id из кода: в каком наборе он лежит и номер на листе (если выгружен)."""
    numbers = {r["custom_emoji_id"]: r["number"] for r in rows}
    result = []
    for start in range(0, len(ids), 200):  # лимит getCustomEmojiStickers
        for sticker in await bot.get_custom_emoji_stickers(ids[start : start + 200]):
            result.append(
                {
                    "custom_emoji_id": sticker.custom_emoji_id,
                    "char": sticker.emoji,
                    "set": sticker.set_name,
                    "number": numbers.get(sticker.custom_emoji_id, ""),
                }
            )
    return result


async def export(bot, names: list[str], out_dir: Path = OUT_DIR) -> None:
    await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
    rows = []
    for name in names:
        try:
            rows += await export_pack(bot, name, out_dir)
        except TelegramAPIError as error:
            print(f"{name}: не удалось ({error})")
    write_csv(out_dir / "emoji.csv", rows)
    write_csv(
        out_dir / "existing_ids.csv", await lookup_existing(bot, code_ids(), rows)
    )
    print(f"Готово: {out_dir}")


async def main(args: list[str]) -> None:
    if not shutil.which("ffmpeg"):
        print("ffmpeg не найден: WebM-эмодзи будут на листах знаком «?»")
    bot = Bot(token=settings.BOT_TOKEN)
    try:
        await export(bot, [set_name(a) for a in args] or [DEFAULT_PACK])
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
