"""Шлюз согласия на уровне апдейта (зовёт `admin.middleware.AccessMiddleware`).

Без принятых условий текущей версии (`consent.has_consent`):
- личка: проходят `/start`, `/paysupport`, `/terms`, выбор языка, кнопки согласия, кнопки
  рассылок и игр (их нажимают соперники, не пользователи бота); на остальное — экран согласия (не чаще раза в `PROMPT_EVERY_DM` секунд);
- бизнес-апдейты владельца отбрасываются целиком (архив, команды, автоответчик, linkscan),
  владельцу — напоминание в личку не чаще раза в `PROMPT_EVERY_BIZ` секунд;
- подключение (`business_connection`), оплата (`pre_checkout_query`, `successful_payment`)
  и прочие апдейты проходят: начатая оплата не срывается, подключение просит согласие само."""

import time

from app.features.games.callbacks import GAME_PREFIXES
from app.features.menu.consent import has_consent
from app.platform.i18n import t
from app.platform.tasks import spawn
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

OPEN_COMMANDS = frozenset({"start", "paysupport", "terms"})
# действия меню без побочных эффектов: остальные `m:` меняют настройки раньше, чем меню
# успеет показать согласие (`main` само приведёт к экрану согласия)
OPEN_MENU_ACTIONS = frozenset(
    {"lang", "consent", "agree", "no", "main", "docs", "paysupport"}
)
# кнопки рассылок: служебная рассылка («примите новые условия») идёт и без согласия,
# её кнопки ведут в меню, а меню само покажет согласие
OPEN_CALLBACK_PREFIXES = ("bc:", *GAME_PREFIXES)

PROMPT_EVERY_DM = 30
PROMPT_EVERY_BIZ = 12 * 3600
_prompted: dict[tuple[str, int], float] = {}


def _due(kind: str, user_id: int, every: int) -> bool:
    now = time.monotonic()
    if now - _prompted.get((kind, user_id), -every) < every:
        return False
    _prompted[(kind, user_id)] = now
    return True


def _command(text: str | None) -> str | None:
    if not text or not text.startswith("/"):
        return None
    return text.split(maxsplit=1)[0][1:].split("@")[0].lower()


def is_open(update) -> bool:
    """Личный апдейт, который работает и без согласия."""
    if message := update.message:
        return _command(getattr(message, "text", None)) in OPEN_COMMANDS
    if callback := update.callback_query:
        data = callback.data or ""
        if data.startswith(OPEN_CALLBACK_PREFIXES):
            return True
        parts = data.split(":")
        return parts[0] == "m" and len(parts) > 1 and parts[1] in OPEN_MENU_ACTIONS
    return True


async def blocked(update, bot, user_id: int, kind: str) -> bool:
    """True — апдейт отброшен: нет согласия текущей версии."""
    if kind not in ("dm", "biz") or await has_consent(user_id):
        return False
    if kind == "biz":
        if _due("biz", user_id, PROMPT_EVERY_BIZ):
            spawn(_prompt(bot, user_id), name="consent_prompt")
        return True
    if is_open(update):
        return False
    if callback := update.callback_query:
        locale = await get_locale(user_id)
        await bot.answer_callback_query(
            callback.id, text=t("menu.consent.toast", locale), show_alert=True
        )
    if _due("dm", user_id, PROMPT_EVERY_DM):
        await _prompt(bot, user_id)
    return True


async def _prompt(bot, user_id: int) -> None:
    """Экран согласия в личку; человек мог не писать боту (403) — это не ошибка."""
    from app.features.menu.bot import prompt_consent  # лениво: меню тянет много фич

    try:
        await prompt_consent(bot, user_id, user_id)
    except Exception:
        log_suppressed("app/features/menu/consent_bot.py:prompt", benign=True)
