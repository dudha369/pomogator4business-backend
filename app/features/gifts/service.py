"""Видео-карточка подарка: скачать TGS, нарисовать, закодировать и закэшировать.

Тяжёлое (бесплатный Render, 0,1 CPU): один рендер за раз, общий таймаут, готовый
результат кэшируется по подарку (`bot_assets` хранит `file_id` по боту, `BlobCache` —
байты), неудача кэшируется ненадолго. Любой сбой даёт None — вызывающий показывает
запасной вариант."""

import asyncio
import logging
import time
from dataclasses import dataclass

from app.features.gifts import card, video
from app.features.menu import queries as asset_queries
from app.platform.blob_cache import BlobCache
from config import settings

logger = logging.getLogger("bot.gifts")

CARD_VERSION = (
    "1"  # поднять при смене вида карточки: старые file_id перестанут подходить
)
# байты живут в памяти недолго: после первой отправки повторы идут по `file_id`
_videos = BlobCache(max_entries=8, ttl_found=600)  # (mp4, длительность строкой)
_slot = asyncio.Semaphore(1)


@dataclass
class Ready:
    """Готовая карточка: либо `file_id` (уже загружена этим ботом), либо байты."""

    file_id: str | None = None
    data: bytes | None = None
    duration: float = 0.0


def rss_mb() -> int:
    """Память процесса сейчас (Linux). 0 — узнать не удалось, рендер не запрещаем."""
    try:
        with open("/proc/self/status") as status:
            line = next(x for x in status if x.startswith("VmRSS:"))
        return int(line.split()[1]) // 1024
    except (OSError, StopIteration, ValueError):
        return 0


def _bot_id(bot) -> int:
    return getattr(bot, "id", 0) or 0


def _key(spec: card.CardSpec) -> str:
    return f"gift:{spec.cache_key()}"


async def _download(bot, file_id: str) -> bytes:
    file = await bot.get_file(file_id)
    buffer = await bot.download_file(file.file_path)
    return buffer.read()


async def _render(bot, spec: card.CardSpec, deadline: float):
    model = await _download(bot, spec.model_file_id)
    symbol = None
    if spec.symbol_file_id:
        try:  # узор необязателен: без него карточка тоже красивая
            symbol = await _download(bot, spec.symbol_file_id)
        except Exception:
            logger.warning("Не скачался символ подарка, карточка без узора")
    return await asyncio.to_thread(video.render, spec, model, symbol, deadline=deadline)


async def cached(bot, spec: card.CardSpec) -> Ready | None:
    """Уже готовая карточка без отрисовки, иначе None."""
    if not settings.GIFT_VIDEO:
        return None
    key = _key(spec)
    if file_id := await asset_queries.get_asset(_bot_id(bot), key, CARD_VERSION):
        return Ready(file_id=file_id)
    hit, blob = _videos.get(key)
    return Ready(data=blob[0], duration=float(blob[1])) if hit and blob else None


async def ready(bot, spec: card.CardSpec) -> Ready | None:
    """Карточка для отправки или None (выключено, не вышло, не успели)."""
    if not settings.GIFT_VIDEO:
        return None
    key = _key(spec)
    file_id = await asset_queries.get_asset(_bot_id(bot), key, CARD_VERSION)
    if file_id:
        return Ready(file_id=file_id)
    hit, blob = _videos.get(key)
    if hit:
        return Ready(data=blob[0], duration=float(blob[1])) if blob else None
    limit = settings.GIFT_VIDEO_TIMEOUT
    try:
        # ждём очередь вне срока: иначе подарок в очереди считался бы неудачным
        async with _slot:
            if (used := rss_mb()) > settings.GIFT_RENDER_MAX_RSS_MB:
                # не кэшируем: памяти может снова хватить уже через минуту
                logger.warning("Карточка подарка пропущена: занято %s МБ", used)
                return None
            async with asyncio.timeout(limit + 5):
                result = await _render(bot, spec, time.monotonic() + limit)
    except Exception:
        logger.exception("Карточка подарка не собралась")
        result = None
    if result is None:
        _videos.put(key, None)  # не пробуем снова несколько минут
        return None
    data, duration = result
    _videos.put(key, (data, str(duration)))
    return Ready(data=data, duration=duration)


async def remember(bot, spec: card.CardSpec, file_id: str) -> None:
    """Запомнить `file_id` отправленной карточки: повтор того же подарка уйдёт мгновенно."""
    await asset_queries.save_asset(
        _bot_id(bot), _key(spec), CARD_VERSION, "animation", file_id
    )
