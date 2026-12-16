"""Кнопки под уведомлениями архива."""

from aiogram.types import InlineKeyboardMarkup

from app.features.archive.render.classic import forward_link, user_link
from app.features.archive.service import gift_summary
from app.features.archive.snapshot import GIFT_KINDS
from app.platform.i18n import t
from app.platform.telegram.buttons import button

_PRIVACY_ERRORS = ("BUTTON_USER_PRIVACY_RESTRICTED", "BUTTON_USER_INVALID")


async def send_with_sender_keyboard(send, locale, sender, snap, **kwargs):
    """`await send(markup)`. Без кнопки профиля повторяем ТОЛЬКО если Telegram отверг
    именно её (приватность); любая другая ошибка уходит вызывающему с первой попытки."""
    try:
        return await send(sender_keyboard(locale, sender, snap, **kwargs))
    except Exception as exc:
        if not any(code in str(exc) for code in _PRIVACY_ERRORS):
            raise
    return await send(sender_keyboard(locale, sender, snap, profile=False, **kwargs))


def link_keyboard(locale, username, message_id):
    """«Перейти к сообщению»: ссылка, если есть username, иначе тост."""
    label = t("archive.open_message_button", locale)
    if username:
        item = button(
            label,
            "link",
            "primary",
            url=f"https://t.me/{username}/{message_id}",
        )
    else:
        item = button(
            label,
            "link",
            callback_data="archive:link_unavailable",
        )
    return InlineKeyboardMarkup(inline_keyboard=[[item]])


def delete_keyboard(locale, callback="archive:delete_notice"):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                button(
                    t("archive.delete_notice_button", locale),
                    "trash",
                    "danger",
                    callback_data=callback,
                )
            ]
        ]
    )


def sender_keyboard(
    locale, sender, snap, *, profile=True, own=False, banner=True, banner_key=None
):
    """Кнопки под содержимым, к которому нельзя дописать подпись (стикер, кружок,
    геолокация, контакт, подарок). Сверху серая «заглушка» со статусом, ниже цветные
    рабочие кнопки: профиль и «переслано от» (синие), «Удалить у себя» (красная)."""
    rows = []
    if banner:
        rows.append(
            [
                button(
                    t(
                        banner_key
                        or (
                            "archive.btn_deleted_own" if own else "archive.btn_deleted"
                        ),
                        locale,
                    ),
                    "archive",
                    callback_data="archive:info:rescued"
                    if banner_key
                    else "archive:info",
                )
            ]
        )
    if banner and snap.get("kind") in GIFT_KINDS and gift_summary(snap):
        rows.append(
            [
                button(
                    gift_summary(snap),
                    "gift",
                    callback_data="archive:info",
                )
            ]
        )
    link = user_link(sender.get("id"), sender.get("username"))
    if profile and link:
        name = sender.get("name") or "—"
        rows.append(
            [
                button(
                    t("archive.btn_sender", locale, name=name),
                    "user",
                    "primary",
                    url=link,
                )
            ]
        )
    forward = snap.get("forward")
    if forward:
        label = t(
            "archive.btn_forwarded",
            locale,
            name=forward.get("name") or forward.get("signature") or "—",
        )
        href = forward_link(forward)
        if href:
            item = button(
                label,
                "forward",
                "primary",
                url=href,
            )
        else:
            item = button(
                label,
                "forward",
                callback_data="archive:info",
            )
        rows.append([item])
    rows.append(delete_keyboard(locale).inline_keyboard[0])
    return InlineKeyboardMarkup(inline_keyboard=rows)
