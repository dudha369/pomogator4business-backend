"""Смена имени или username видна сразу по сообщению собеседника (без юзербота)."""

import time

from app.features.watch import queries, wake

_seen: dict[tuple[int, int], tuple] = {}


async def note_sender(owner_id: int, user) -> None:
    if user is None or user.id not in await queries.watched_ids(owner_id):
        return
    current = (user.first_name, user.last_name, user.username)
    previous = _seen.get((owner_id, user.id))
    _seen[(owner_id, user.id)] = current
    if previous is not None and previous != current:
        await queries.request_check(owner_id, user.id)
        wake.nudge()
    elif await queries.retry_failed(owner_id, user.id, int(time.time()) - 60):
        wake.nudge()


async def watch_step(handler, message, data):
    inc = data["inc"]
    if not inc.is_owner and message.chat.type == "private":
        await note_sender(inc.connection["owner_id"], message.from_user)
    return await handler(message, data)
