"""Собственный эмодзи-пак бота: значки, которых нет в основном паке. Рисуются кодом.

Запуск из папки бэкенда (BOT_TOKEN и ADMIN_USER_IDS берутся из .env):
    uv run python scripts/build_emoji_pack.py            # добавить недостающее
    uv run python scripts/build_emoji_pack.py --replace  # залить перерисованное
Создаёт набор (владелец — первый id из ADMIN_USER_IDS) или дозаполняет его и печатает
строки для класса `E` в `app/platform/emoji.py`."""

import asyncio
import gzip
import json
import re
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InputSticker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings
from scripts.game_art import ICONS as GAME_ICONS

REGISTRY_FILE = Path(__file__).parents[1] / "app/platform/emoji.py"


def _ease(points: list[tuple[int, list[float]]]) -> dict:
    """Ключевые кадры с той же кривой, что у значков `tgmacicons`."""
    curve = {"i": {"x": 0.4, "y": 1}, "o": {"x": 0.6, "y": 0}}
    frames = [{**curve, "t": t, "s": value} for t, value in points[:-1]]
    return {"a": 1, "k": [*frames, {"t": points[-1][0], "s": points[-1][1]}]}


def animated(name: str, vertices: list[list[float]], shift: int, width: int) -> bytes:
    """TGS (Lottie в gzip): ломаная на поле 180x180, качание на ±`shift` из 512.

    Движение (вправо, влево, на место) как у #68 основного пака, но вдвое спокойнее."""
    still = [[0, 0]] * len(vertices)
    path = {"i": still, "o": still, "v": vertices, "c": False}
    offsets = [(0, 0), (20, shift), (42, -shift), (60, 0)]
    stroke = {
        "ty": "st", "c": {"a": 0, "k": [0, 0, 0, 1]}, "o": {"a": 0, "k": 100},
        "w": {"a": 0, "k": width}, "lc": 2, "lj": 2,
    }  # fmt: skip
    transform = {
        "ty": "tr", "p": {"a": 0, "k": [90, 90]}, "a": {"a": 0, "k": [0, 0]},
        "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100},
    }  # fmt: skip
    layer = {
        "ind": 1, "ty": 4, "nm": "icon", "ip": 0, "op": 180, "st": 0,
        "ks": {
            "o": {"a": 0, "k": 100},
            "r": {"a": 0, "k": 0},
            "a": {"a": 0, "k": [90, 90, 0]},
            "p": _ease([(t, [256 + x, 256, 0]) for t, x in offsets]),
            "s": {"a": 0, "k": [284.444, 284.444, 100]},
        },
        "shapes": [
            {"ty": "gr", "it": [{"ty": "sh", "ks": {"a": 0, "k": path}}, stroke, transform]}
        ],
    }  # fmt: skip
    data = {
        "tgs": 1, "v": "5.9.6", "fr": 60, "ip": 0, "op": 180, "w": 512, "h": 512,
        "nm": name, "layers": [layer],
    }  # fmt: skip
    return gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0)


# имя в реестре → (анимация, запасной символ). Порядок менять нельзя: по нему ищутся id.
ICONS = {
    # сдвинут вправо: у узкой стрелки по центру между ней и подписью оставалась пустота
    "back": (animated("back", [[44, -44], [-6, 0], [44, 44]], 30, 13), "◀️"),
}
# «back» первым: id ищутся по позиции в наборе
ICONS |= GAME_ICONS
# зеркальная «назад» с той же анимацией; только в конец: id ищутся по позиции
ICONS["next"] = (animated("next", [[-44, -44], [6, 0], [-44, 44]], -30, 13), "▶️")


def _sticker(name: str) -> InputSticker:
    data, char = ICONS[name]
    file = BufferedInputFile(data, f"{name}.tgs")
    return InputSticker(sticker=file, format="animated", emoji_list=[char])


async def _patient(call, **kwargs):
    """Telegram ограничивает частоту правки паков: ждём, сколько он просит."""
    while True:
        try:
            return await call(**kwargs)
        except TelegramRetryAfter as error:
            print(
                f"Лимит Telegram, продолжу через {error.retry_after} с. Не закрывайте окно."
            )
            await asyncio.sleep(error.retry_after + 1)


async def build(bot, owner_id: int, replace: bool = False) -> list[str]:
    """Создаёт набор или добавляет недостающее; возвращает строки реестра."""
    set_name = f"pomogator_ui_by_{(await bot.get_me()).username}"
    names = list(ICONS)
    try:
        existing = len((await bot.get_sticker_set(set_name)).stickers)
    except TelegramBadRequest:
        await _patient(
            bot.create_new_sticker_set,
            user_id=owner_id,
            name=set_name,
            title="Pomogator UI",
            stickers=[_sticker(n) for n in names[:50]],
            sticker_type="custom_emoji",
            needs_repainting=True,  # красится в цвет текста, как основной пак
        )
        existing = len(names[:50])
    for name in names[existing:]:
        await _patient(
            bot.add_sticker_to_set,
            user_id=owner_id,
            name=set_name,
            sticker=_sticker(name),
        )
    stickers = (await bot.get_sticker_set(set_name)).stickers
    for name, old in zip(names, stickers, strict=False):
        if replace or not old.is_animated:  # перерисованный или статичный
            await _patient(
                bot.replace_sticker_in_set,
                user_id=owner_id,
                name=set_name,
                old_sticker=old.file_id,
                sticker=_sticker(name),
            )
    stickers = (await bot.get_sticker_set(set_name)).stickers
    print(f"Набор: https://t.me/addemoji/{set_name}")
    return [
        f'    {name} = Emoji("{sticker.custom_emoji_id}", "{ICONS[name][1]}")'
        for name, sticker in zip(names, stickers, strict=False)
    ]


def patch_registry(lines: list[str], path: Path = REGISTRY_FILE) -> None:
    """Вписывает новые id в `E`, чтобы не переносить их руками."""
    text = path.read_text(encoding="utf-8")
    for line in lines:
        name, emoji_id = re.match(r'\s+(\w+) = Emoji\("(\d+)"', line).groups()
        text, found = re.subn(
            rf'^(    {name} = Emoji\()"\d+"', rf'\g<1>"{emoji_id}"', text, flags=re.M
        )
        if not found:
            print(f"Нет {name} в E, добавьте строку вручную:\n{line}")
    path.write_text(text, encoding="utf-8")


async def main() -> None:
    admins = [a.strip() for a in settings.ADMIN_USER_IDS.split(",") if a.strip()]
    if not admins:
        sys.exit("Задайте ADMIN_USER_IDS в .env: это владелец набора")
    bot = Bot(token=settings.BOT_TOKEN)
    try:
        lines = await build(bot, int(admins[0]), "--replace" in sys.argv)
        print(*lines, sep="\n")
        patch_registry(lines)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
