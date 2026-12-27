"""Карточки обычных подарков заранее: каталог отрисовывается один раз, `file_id`
запоминается в БД, и уведомления уходят без ожидания. Заодно видно все фоны."""

import logging

from app.features.gifts import card, present, service

logger = logging.getLogger("bot.gifts")


async def catalog(bot, chat_id: int) -> tuple[int, int]:
    """(отрисовано, не вышло); уже готовые пропускаются."""
    done = failed = 0
    for gift in (await bot.get_available_gifts()).gifts:
        data = gift.model_dump(mode="json", exclude_none=True)
        spec = card.spec_from_payload({"gift": data})
        if spec is None or await service.cached(bot, spec) is not None:
            continue
        try:
            ready = await service.ready(bot, spec)
            if ready is None:
                failed += 1
                continue
            label = f"{gift.sticker.emoji or ''} {gift.star_count}".strip()
            await present.send_ready(bot, chat_id, spec, ready, label, None)
            done += 1
        except Exception:
            failed += 1
            logger.warning("Карточка каталога не готова", exc_info=True)
    await bot.send_message(chat_id, f"Готово: {done}, не вышло: {failed}.")
    return done, failed
