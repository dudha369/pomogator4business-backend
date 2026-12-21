"""Пассивный модуль `scam`: шаг конвейера для нового собеседника (логика — features/scamcheck)."""

from app.features.admin import gate
from app.features.chats.queries import mark_known_chat
from app.features.scamcheck.bot import handle_new_contact
from app.platform.telegram.registry import registry

registry.register_passive_module("scam")


async def new_contact_step(handler, message, data):
    """Middleware: проверка нового контакта (scam) или хотя бы пометка «знакомый»."""
    inc = data["inc"]
    if not inc.is_owner:
        owner_id = inc.connection["owner_id"]
        if inc.enabled("scam") and await gate.feature_on("scamcheck", owner_id):
            await handle_new_contact(inc.bot, inc.connection, inc.message)
        else:
            await mark_known_chat(inc.connection["owner_id"], inc.chat_id)
    return await handler(message, data)
