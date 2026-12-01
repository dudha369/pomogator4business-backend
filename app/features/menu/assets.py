"""Медиа экранов меню: какой файл лежит под экран и кэш `file_id` по ботам. Без aiogram.

Файлы кладутся в `assets/menu/<ключ>.<mp4|jpg|jpeg|png|webp>`. Нет файла — экран без медиа
(так и должно быть, пока оформления нет). Видео — MP4 H.264 без звука: Telegram показывает
его как зацикленную анимацию (`sendAnimation`, лимит Bot API — 50 МБ; фото — 10 МБ).
Подпись у медиа — до 1024 символов, поэтому экран с длинным текстом идёт без медиа."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.features.menu import queries
from config import ROOT_DIR

ASSETS_DIR = ROOT_DIR / "assets" / "menu"
CAPTION_LIMIT = 1024
MAX_BYTES = {"animation": 50 * 1024 * 1024, "photo": 10 * 1024 * 1024}
_EXT = {
    ".mp4": "animation",
    ".jpg": "photo",
    ".jpeg": "photo",
    ".png": "photo",
    ".webp": "photo",
}

# экраны, у которых общий файл (иначе ключ = имя экрана до двоеточия)
_SHARED = {
    "mirror_add": "mirror",
    "mirror_off": "mirror",
    "fg": "fn",
    "fm": "fn",
    "declined": "consent",
}


@dataclass(frozen=True)
class Asset:
    key: str
    path: Path
    kind: str  # animation | photo
    version: str  # отпечаток содержимого


def asset_key(screen: str) -> str:
    """Ключ файла для экрана: `tut:archive` → `tut_archive`, `set_tz` → `set`."""
    if screen.startswith("tut:"):
        return "tut_" + screen[4:]
    base = screen.split(":")[0]
    if base.startswith("set"):
        return "set"
    return _SHARED.get(base, base)


_versions: dict[Path, tuple[int, int, str]] = {}


def _version(path: Path) -> str:
    stat = path.stat()
    cached = _versions.get(path)
    if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        return cached[2]
    digest = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    _versions[path] = (stat.st_mtime_ns, stat.st_size, digest)
    return digest


def find(key: str) -> Asset | None:
    """Файл под ключ или None. Слишком большой для Bot API — как будто файла нет."""
    for ext, kind in _EXT.items():
        path = ASSETS_DIR / f"{key}{ext}"
        if path.is_file():
            if path.stat().st_size > MAX_BYTES[kind]:
                return None
            return Asset(key, path, kind, _version(path))
    return None


async def cached_file_id(bot_id: int, asset: Asset) -> str | None:
    return await queries.get_asset(bot_id, asset.key, asset.version)


async def remember(bot_id: int, asset: Asset, file_id: str) -> None:
    await queries.save_asset(bot_id, asset.key, asset.version, asset.kind, file_id)


async def forget(bot_id: int, asset: Asset) -> None:
    await queries.drop_asset(bot_id, asset.key, asset.version)
