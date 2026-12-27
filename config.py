import hashlib
from pathlib import Path

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).parent.absolute()


def _derive_webhook_secret(bot_token: str) -> str:
    digest = hashlib.sha256(f"pomogator4business-webhook:{bot_token}".encode())
    return digest.hexdigest()


class Settings(BaseSettings):
    BOT_TOKEN: str
    DB_URL: str

    WEBAPP_URL: str = ""
    # статьи с условиями и политикой (например, на telegra.ph); пусто — ссылок в меню нет
    TERMS_URL: str = ""
    PRIVACY_URL: str = ""
    # как часто обновляется last_seen в bot_users (минут на пользователя)
    BOT_USERS_TOUCH_MINUTES: int = 10
    VT_API_KEY: str = ""
    DEFAULT_PREFIX: str = "."

    WEBHOOK_PATH: str = "/webhook"
    MIRROR_WEBHOOK_PATH: str = "/webhook/mirror"
    WEBHOOK_BASE_URL: str = ""
    WEBHOOK_SECRET_RAW: str = Field(default="", alias="WEBHOOK_SECRET")

    # режим обслуживания: API отвечает 503 maintenance_mode (бот при этом работает)
    MAINTENANCE_MODE: bool = False
    # ограничение доступа к мини-приложению: id через запятую; пусто — доступ у всех
    ALLOWED_USER_IDS: str = ""

    # владелец проекта: id через запятую; безлимитный план (app/features/limits)
    ADMIN_USER_IDS: str = ""
    # админ-панель (app/features/admin): аварийный выход, пороги, сроки хранения
    ADMIN_FLAGS_OFF: bool = False  # игнорировать app_flags (перерыв, доступ, функции)
    ADMIN_WARN_LIMIT: int = 3  # предупреждений до автобана
    ADMIN_WARN_BAN_HOURS: int = 24  # срок автобана
    DB_SIZE_ALERT_MB: int = 400  # оповестить админов, если БД больше (0 — выкл.)
    USERBOT_REVOKE_ALERT: int = 3  # столько отозванных сессий юзербота — оповещение
    ADMIN_ACTIONS_PER_MINUTE: int = 30  # лимит изменяющих действий одного админа
    ADMIN_AUDIT_RETENTION_DAYS: int = 365
    USER_DAILY_RETENTION_DAYS: int = 400
    # рассылки (задача 31)
    BROADCAST_RATE_PER_SEC: int = (
        25  # общий лимит Telegram около 30 в секунду на весь бот
    )
    BROADCAST_DELIVERY_RETENTION_DAYS: int = 30  # получатели и нажатия
    BROADCAST_RETENTION_DAYS: int = 365  # сами рассылки (счётчики), 0 — вечно
    DB_KEEPALIVE_MINUTES: int = 30  # лёгкий запрос к БД раз в N минут; 0 — выкл
    BROADCAST_AUTOPAUSE_ERRORS: int = 5  # подряд не пользовательских отказов -> пауза
    BROADCAST_MAX_RECIPIENTS: int = 100000
    # подарки (app/features/gifts)
    GIFT_VIDEO: bool = True  # карточка подарка видео; False — только стикер как раньше
    # коллекционный подарок в наблюдении — превью ссылки t.me/nft, без отрисовки
    GIFT_NFT_PREVIEW: bool = True
    GIFT_VIDEO_TIMEOUT: int = 60  # секунд на скачивание и рендер одной карточки
    GIFT_SHAPES_RETENTION_DAYS: int = 90  # формы апдейтов про подарки, 0 — вечно
    # безопасность и антиабьюз (app/features/security): пороги консервативные, подбираем по данным
    # подписки и рефералы (app/features/billing)
    BILLING_GRACE_DAYS: int = (
        7  # после окончания тарифа срок хранения ещё считается по нему
    )
    TRIAL_DAYS: int = 7  # пробная неделя Pro при первом бизнес-подключении (0 — выкл.)
    REFERRAL_REWARD_DAYS: int = (
        3  # Pro пригласившему за активацию приглашённого (0 — выкл.)
    )
    REFERRAL_HOLD_HOURS: int = (
        24  # подключение должно продержаться, прежде чем платим награду
    )
    REFERRAL_ACTIVATION_DAYS: int = (
        30  # окно: подключить бизнес-бота после перехода по ссылке
    )
    REFERRAL_MAX_REWARDS: int = 10  # потолок наград на пригласившего
    REFERRAL_BURST_PER_HOUR: int = 10  # новых по одной ссылке за час: сигнал в security
    SUPPORT_URL: str = (
        ""  # ссылка «Связаться» (заморозка, /paysupport, /terms); необязательно
    )
    SUPPORT_EMAIL: str = ""  # почта поддержки для /paysupport и /terms; необязательно
    # жёсткое согласие: без «Принимаю» бот, мини-приложение и архив стоят; false — аварийно выкл
    CONSENT_GATE: bool = True
    SECURITY_AUTOFREEZE: bool = (
        True  # False — только жалобы, без автоматической заморозки
    )
    SECURITY_WEIGHTS: str = ""  # `вид=вес,…`, не названные берут значения из кода
    SECURITY_WINDOW_HOURS: int = 24  # события старше окна в оценку не входят
    SECURITY_HALF_LIFE_HOURS: float = (
        6.0  # вес события вдвое меньше через столько часов
    )
    SECURITY_COMPLAINT_SCORE: float = 30.0  # порог жалобы администраторам
    SECURITY_FREEZE_SCORE: float = 60.0  # порог автозаморозки (после жалобы)
    SECURITY_FREEZE_AFTER_MINUTES: int = (
        10  # сколько жалоба ждёт человека до автозаморозки
    )
    SECURITY_COMPLAINT_COOLDOWN_HOURS: int = 24  # повторная жалоба на того же человека
    SECURITY_FREEZE_HOURS: int = 1  # срок заморозки по умолчанию
    SECURITY_EVENTS_RETENTION_DAYS: int = 30
    SECURITY_DM_PER_MINUTE: int = 40  # сообщений и нажатий в личке бота на человека
    SECURITY_GAME_PER_MINUTE: int = 120  # ходов в играх на человека
    SECURITY_API_PER_MINUTE: int = 240  # запросов мини-приложения на человека
    SECURITY_CMD_BURST_PER_MINUTE: int = (
        60  # команд владельца в бизнес-чатах (только сигнал)
    )
    SECURITY_FLUSH_SECONDS: int = 5  # как часто сигналы пишутся в БД и оцениваются
    # лимиты планов: `метрика=число,…` (-1 — без лимита), см. app/features/limits/plans.py;
    # не названные метрики берут значения из кода
    PLAN_LIMITS_FREE: str = ""
    PLAN_LIMITS_PRO: str = ""
    PLAN_LIMITS_MAX: str = ""

    # пауза между одинаковыми предупреждениями владельцу (код из app/features/alerts/catalog.py)
    ALERT_COOLDOWN_HOURS: float = 6

    # Шифрование содержимого в БД (app/features/vault). Мастер-ключи: «версия:base64url»
    # через запятую, первый — активный: `2:<ключ>,1:<старый ключ>`. Сгенерировать:
    # `uv run python scripts/gen_master_key.py`. КОПИЮ хранить вне Render: потеряв ключ,
    # данные не восстановить. Пусто — шифрование выключено (только пока в БД нет шифротекста).
    DATA_MASTER_KEYS: str = ""
    # сколько последних записей архива просматривает поиск (шифротекст в SQL не ищется)
    ARCHIVE_SEARCH_SCAN: int = 3000
    # потолок строк на таблицу за один проход фонового шифрования старых данных
    VAULT_BACKFILL_MAX: int = 20000

    # Юзербот (app/features/userbot): один api_id приложения на всех. Получить на
    # my.telegram.org → API development tools. Не заданы — юзербот выключен.
    TELEGRAM_API_ID: int = 0
    TELEGRAM_API_HASH: str = ""
    # файлы юзербота (только в чатах, где включено «Файлы»): максимум на файл, байты
    USERBOT_MEDIA_MAX_BYTES: int = 20 * 1024 * 1024
    USERBOT_MEDIA_TIMEOUT: int = 120  # секунд на скачивание одного файла
    # список диалогов для экрана выбора чатов: сколько запрашиваем у Telegram
    # наблюдение за профилями: лимиты Telegram не опубликованы, опрос редкий
    # интервал проверки профиля — метрика тарифа `watch_interval_minutes`
    WATCH_SPACING_SECONDS: int = 1
    WATCH_HISTORY_DAYS: int = 90
    USERBOT_DIALOGS_MAX: int = 300
    # массовое удаление: уведомления одного чата копятся BURST_WINDOW секунд;
    # больше BURST_THRESHOLD сообщений — вместо них одна сводка с числом
    USERBOT_BURST_WINDOW: float = 5
    USERBOT_BURST_THRESHOLD: int = 5

    KEEP_MEDIA_BYTES: bool = False
    ARCHIVE_RICH: bool = True
    # Какие типы файлов показывать в Rich. Голосовые по умолчанию обычные: на iPhone
    # Rich показывает их как аудио «Unknown track». Уберите тип из списка, если в Rich
    # он выглядит слишком крупным: он уйдёт обычным сообщением с подписью.
    ARCHIVE_RICH_KINDS: str = "photo,video,animation,audio,document"
    # Как показывать альбом в Rich: slideshow (листается) или collage (плитка).
    ARCHIVE_ALBUM_STYLE: str = "slideshow"
    MEDIA_RETENTION_DAYS: int = 14
    ARCHIVE_MEDIA_RETENTION_DAYS: int = 90
    # «окно слежения» (копия сообщений, чтобы показать удалённое/изменённое): 14 дней
    HISTORY_RETENTION_DAYS: int = 14
    # технические потолки на ПОДКЛЮЧЕНИЕ (бизнес-бот и юзербот отдельно); сверх них
    # самые старые строки окна обрезаются, 0 = без потолка. Защита базы от шумных чатов.
    HISTORY_MAX_PER_CONNECTION: int = 100000
    HISTORY_MEDIA_MAX_MB: int = 200
    ARCHIVE_RETENTION_DAYS: int = 0
    MESSAGE_LOG_KEEP: int = 20000
    # записи журнала .del/.panic старше этого срока удаляются (0 = только лимит MESSAGE_LOG_KEEP)
    MESSAGE_LOG_RETENTION_DAYS: int = 30
    # сколько строк history за проход очистки избавлять от ненужного raw_json (0 = выключено)
    RAW_JSON_SCRUB_BATCH: int = 2000

    # Linkscan (app/features/linkscan): провайдеры без ключа пропускаются
    URLHAUS_AUTH_KEY: str = ""  # бесплатный ключ abuse.ch (auth.abuse.ch)
    SAFE_BROWSING_API_KEY: str = (
        ""  # Google Safe Browsing v4 (только некоммерческое использование)
    )
    # VirusTotal (ключ — VT_API_KEY выше): публичный API 4/мин, 500/сутки, только некоммерческий.
    # Для публичного сервиса выключить: LINKSCAN_VT_ENABLED=false
    LINKSCAN_VT_ENABLED: bool = True
    LINKSCAN_VT_DAILY_LIMIT: int = (
        400  # с запасом: тот же ключ использует команда .check
    )
    LINKSCAN_CACHE_TTL_HOURS: float = 24
    LINKSCAN_MAX_LINKS: int = 5  # ссылок из одного сообщения

    # Scamcheck (app/features/scamcheck): проверка нового собеседника по открытым базам, без ключей.
    # Во внешние базы уходит только числовой id. Условия баз — не проверены юридически.
    SCAMCHECK_CAS: bool = True  # api.cas.chat (Combot Anti-Spam)
    SCAMCHECK_LOLS: bool = True  # api.lols.bot
    SCAMCHECK_CAS_PER_MIN: int = 30
    SCAMCHECK_LOLS_PER_MIN: int = 30
    SCAMCHECK_LOLS_SPAM_FACTOR: float = (
        0  # >0: такой показатель спама у lols = подозрение
    )
    SCAMCHECK_HIT_TTL_MINUTES: int = 360  # находка в базе
    SCAMCHECK_CLEAN_TTL_MINUTES: int = 30  # «не найден»
    SCAMCHECK_TIMEOUT: float = 3  # секунд на ответ одной базы

    AI_API_KEY: str = ""
    AI_MODEL: str = "claude-haiku-5-5"
    AI_API_URL: str = "https://api.anthropic.com/v1/messages"

    # Наблюдаемость (app/features/ops): оповещения администраторам (ADMIN_USER_IDS)
    HEALTH_SECRET: str = ""  # заголовок X-Health-Secret для GET /health/deep; пусто — только initData админа
    OPS_REPEAT_MINUTES: int = 60  # повтор той же ошибки — не чаще
    OPS_BURST_THRESHOLD: int = 20  # событий за 5 минут = «всплеск»
    OPS_MAX_PER_HOUR: int = 10  # потолок обычных оповещений в час
    ERROR_EVENTS_RETENTION_DAYS: int = 30
    SKIP_MIGRATION_CHECK: bool = (
        False  # аварийный выход: не сверять миграции при старте
    )
    RENDER_GIT_COMMIT: str = ""  # Render отдаёт сам
    BUILD_SHA: str = ""  # запасной источник версии сборки

    # Документация API (/docs, /openapi.json) — только для разработки
    ENABLE_DOCS: bool = False

    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000

    CORS_ORIGINS_RAW: str = Field(default="", alias="CORS_ORIGINS")

    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    @computed_field
    @property
    def WEBHOOK_URL(self) -> str | None:
        if not self.WEBHOOK_BASE_URL:
            return None
        return f"{self.WEBHOOK_BASE_URL}{self.WEBHOOK_PATH}"

    @computed_field
    @property
    def WEBHOOK_SECRET(self) -> str:
        return self.WEBHOOK_SECRET_RAW or _derive_webhook_secret(self.BOT_TOKEN)

    @property
    def BUILD(self) -> str:
        return (self.RENDER_GIT_COMMIT or self.BUILD_SHA)[:7] or "unknown"

    @property
    def USERBOT_CONFIGURED(self) -> bool:
        return bool(self.TELEGRAM_API_ID and self.TELEGRAM_API_HASH)

    @computed_field
    @property
    def CORS_ORIGINS(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS_RAW.split(",")
            if origin.strip()
        ]


settings = Settings()

TORTOISE_ORM = {
    "connections": {"default": settings.DB_URL},
    "apps": {
        "models": {
            "models": [
                "db.models.connection",
                "db.models.module_settings",
                "app.features.echo.models",
                "app.features.autoresponder.models",
                "app.features.mute.models",
                "app.features.ops.models",
                "app.features.story.models",
                "app.features.chats.models",
                "db.models.command_alias",
                "app.features.templates.models",
                "app.features.ai.models",
                "app.features.reminders.models",
                "app.features.history.models",
                "app.features.archive.models",
                "app.features.profile.models",
                "app.features.mirror.models",
                "app.features.emoji_clock.models",
                "db.models.user_locale",
                "app.features.voice_effects.models",
                "app.features.scheduled.models",
                "app.features.games.models",
                "app.features.alerts.models",
                "app.features.linkscan.models",
                "app.features.vault.models",
                "app.features.userbot.models",
                "app.features.watch.models",
                "app.features.limits.models",
                "app.features.menu.models",
                "app.features.admin.models",
                "app.features.gifts.models",
                "app.features.security.models",
                "app.features.billing.models",
                "app.features.broadcast.models",
                "aerich.models",
            ],
            "default_connection": "default",
        }
    },
}
