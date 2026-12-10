from datetime import UTC, datetime

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F

from app.features.gifts.models import GiftEventShape


async def record_shape(update_type: str, shape_hash: str, shape: dict) -> bool:
    """Записать форму; True — форма новая."""
    now = datetime.now(UTC)
    changed = await GiftEventShape.filter(shape_hash=shape_hash).update(
        count=F("count") + 1, last_at=now
    )
    if changed:
        return False
    try:
        await GiftEventShape.create(
            shape_hash=shape_hash, update_type=update_type, shape=shape, last_at=now
        )
    except IntegrityError:  # параллельный апдейт успел раньше
        await GiftEventShape.filter(shape_hash=shape_hash).update(
            count=F("count") + 1, last_at=now
        )
        return False
    return True


async def purge_older_than(cut: datetime) -> int:
    return await GiftEventShape.filter(last_at__lt=cut).delete()
