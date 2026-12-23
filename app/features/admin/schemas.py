"""Модели ответов и запросов `/api/admin/*` (метаданные и счётчики, без содержимого)."""

from typing import Literal

from pydantic import BaseModel, Field


class AdminMeOut(BaseModel):
    role: Literal["root", "admin", "support"] | None
    permissions: list[str]


class AdminMaintenanceOut(BaseModel):
    mode: Literal["soft", "full"]
    text: str | None
    starts_at: int | None
    until: int | None
    active: bool


class AdminAccessOut(BaseModel):
    mode: Literal["open", "admins", "beta"]
    new_per_day: int | None


class AdminFeatureOut(BaseModel):
    name: str
    mode: Literal["on", "off", "list"]
    reason: str | None


class AdminOverviewOut(BaseModel):
    users: int
    new_24h: int
    dau: int
    wau: int
    mau: int
    banned: int
    business: int
    paid_pro: int
    paid_max: int
    archive_entries: int
    archive_bytes: int
    maintenance: AdminMaintenanceOut | None
    access: AdminAccessOut
    features: list[AdminFeatureOut]


class AdminAnnouncementOut(BaseModel):
    id: int
    text: str


class AdminAppStatusOut(BaseModel):
    """Для всех пользователей: баннер планового перерыва и выключенные функции."""

    maintenance: AdminMaintenanceOut | None
    features_off: list[str]
    announcement: AdminAnnouncementOut | None = None  # объявление-баннер (задача 31)


class AdminUserRow(BaseModel):
    user_id: int
    username: str | None
    name: str | None
    first_seen: int | None
    last_seen: int | None
    source: str | None
    banned: bool
    labels: list[str]


class AdminUsersOut(BaseModel):
    total: int
    items: list[AdminUserRow]


class AdminBanOut(BaseModel):
    id: int
    reason: str | None
    until: int | None
    by: int
    created_at: int | None
    lifted: bool
    active: bool


class AdminWarningOut(BaseModel):
    id: int
    reason: str | None
    by: int
    created_at: int | None


class AdminPlanOut(BaseModel):
    plan: str
    source: str
    expires_at: int | None


class AdminLimitOut(BaseModel):
    metric: str
    limit: int | None
    used: int | None
    period: str


class AdminBusinessOut(BaseModel):
    enabled: bool
    since: int | None


class AdminUserbotOut(BaseModel):
    status: str
    connected: bool


class AdminMirrorOut(BaseModel):
    username: str | None
    running: bool


class AdminConnectionsOut(BaseModel):
    business: AdminBusinessOut | None
    userbot: AdminUserbotOut | None
    mirror: AdminMirrorOut | None


class AdminAlertOut(BaseModel):
    code: str
    count: int
    last_at: int


class AdminAuditOut(BaseModel):
    id: int
    actor_id: int
    action: str
    target_id: int | None
    details: dict
    created_at: int | None


class AdminFreezeOut(BaseModel):
    reason: str | None
    until: int
    auto: bool
    by: int  # 0 — поставила система


class AdminSecurityEventOut(BaseModel):
    kind: str
    count: int
    weight: float


class AdminSecurityOut(BaseModel):
    """Оценка риска сейчас и события, давшие её (виды и счётчики, без содержимого)."""

    score: float
    events: list[AdminSecurityEventOut]


class AdminFreezeIn(BaseModel):
    hours: int | None = Field(default=None, ge=1, le=720)
    reason: str | None = Field(default=None, max_length=500)


class AdminFreezeResultOut(BaseModel):
    until: int


class AdminUserCardOut(BaseModel):
    user_id: int
    username: str | None
    name: str | None
    role: Literal["root", "admin", "support"] | None
    first_seen: int | None
    last_seen: int | None
    source: str | None
    locale: str | None
    banned: bool
    freeze: AdminFreezeOut | None
    security: AdminSecurityOut
    bans: list[AdminBanOut]
    warnings: list[AdminWarningOut]
    labels: list[str]
    note: str | None
    plan: AdminPlanOut
    limits: list[AdminLimitOut]
    connections: AdminConnectionsOut
    alerts: list[AdminAlertOut]
    active_days_30: int
    audit: list[AdminAuditOut]


class AdminRow(BaseModel):
    user_id: int
    role: Literal["root", "admin", "support"]
    username: str | None
    name: str | None
    added_by: int | None
    created_at: int | None


# --- запросы ---------------------------------------------------------------------------------


class AdminConfirm(BaseModel):
    """Опасные действия сервер принимает только с явным подтверждением."""

    confirm: bool = False


class AdminBanIn(AdminConfirm):
    reason: str | None = Field(default=None, max_length=500)
    until: int | None = None  # unix-секунды; None — навсегда


class AdminWarnIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class AdminNoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class AdminLabelIn(BaseModel):
    on: bool


class AdminMaintenanceIn(AdminConfirm):
    mode: Literal["soft", "full"] | None  # None — выключить
    text: str | None = Field(default=None, max_length=500)
    starts_at: int | None = None
    until: int | None = None


class AdminAccessIn(BaseModel):
    mode: Literal["open", "admins", "beta"]
    new_per_day: int | None = Field(default=None, ge=0)


class AdminFeatureIn(AdminConfirm):
    mode: Literal["on", "off", "list"]
    reason: str | None = Field(default=None, max_length=500)


class AdminRoleIn(AdminConfirm):
    role: Literal["admin", "support"]


class AdminCountOut(BaseModel):
    count: int


class AdminOkOut(BaseModel):
    ok: bool = True


class AdminWarnOut(BaseModel):
    warnings: int
    auto_ban: bool


class AdminBanResultOut(BaseModel):
    id: int


# --- режим тестирования администратора (задача 37) ---------------------------------------


class AdminTestResetOut(BaseModel):
    """Сколько строк сбросится (или сброшено): счётчики, предупреждения с паузами, модули."""

    counters: int
    alerts: int
    modules: int


class AdminTestStatusOut(BaseModel):
    plan: Literal["free", "pro", "max"] | None  # подмена тарифа
    plan_until: int | None
    sim: dict[str, str]  # имитация: служба → состояние
    reset: AdminTestResetOut


class AdminTestPlanIn(BaseModel):
    plan: Literal["free", "pro", "max"]
    hours: Literal[1, 6, 24]


class AdminTestSimIn(BaseModel):
    service: Literal["business", "userbot", "mirror"]
    state: Literal["ok", "off", "problem", "rights", "disabled"]


class AdminTestNotifyIn(BaseModel):
    code: str | None = None  # None — образцы всех кодов


class AdminTestNotifyOut(BaseModel):
    sent: int
    failed: int
