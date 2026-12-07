"""Схемы `/api/admin/*` задачи 30: тарифы, команды, деньги, статистика, здоровье."""

from typing import Any, Literal

from pydantic import BaseModel, Field

Plan = Literal["free", "pro", "max"]
Period = Literal["day", "week", "month"]


# --- матрица тарифов -----------------------------------------------------------------------
class AdminMatrixFeature(BaseModel):
    name: str
    group: str
    function: bool


class AdminMatrixRule(BaseModel):
    plan: Plan
    feature: str
    enabled: bool
    quota: int | None
    period: Period


class AdminMatrixLimit(BaseModel):
    plan: Plan
    metric: str
    kind: Literal["state", "window", "value"]
    value: int | None
    base: int | None  # значение env/кода: что вернётся, если убрать строку БД
    custom: bool


class AdminPresetLimit(BaseModel):
    plan: Plan
    metric: str
    value: int | None


class AdminPreset(BaseModel):
    limits: list[AdminPresetLimit]
    features: list[AdminMatrixRule]


class AdminMatrixOut(BaseModel):
    plans: list[Plan]
    features: list[AdminMatrixFeature]
    rules: list[AdminMatrixRule]
    limits: list[AdminMatrixLimit]
    preset: AdminPreset


class AdminFeatureChange(BaseModel):
    plan: Plan
    feature: str = Field(max_length=32)
    enabled: bool = True
    quota: int | None = Field(default=None, ge=1)
    period: Period = "day"
    clear: bool = False  # убрать строку: функция снова без ограничений


class AdminLimitChange(BaseModel):
    plan: Plan
    metric: str = Field(max_length=32)
    value: int | None = Field(default=None, ge=0)  # None — без лимита
    clear: bool = False  # убрать строку БД: вернуться к env/коду


class AdminMatrixIn(BaseModel):
    features: list[AdminFeatureChange] = Field(default_factory=list, max_length=300)
    limits: list[AdminLimitChange] = Field(default_factory=list, max_length=100)
    confirm: bool = False


class AdminMatrixWarning(BaseModel):
    kind: Literal["closed", "destructive"]
    plan: Plan
    name: str
    recent_users: int | None = None


class AdminMatrixSaveOut(BaseModel):
    saved: bool
    warnings: list[AdminMatrixWarning]


# --- пользователь: план и лимиты ----------------------------------------------------------
class AdminGrantIn(BaseModel):
    plan: Literal["pro", "max"]
    days: int = Field(ge=1, le=3650)


class AdminGrantOut(BaseModel):
    plan: str
    expires_at: int | None


class AdminOwnerLimitIn(BaseModel):
    value: int | None = Field(default=None, ge=0)
    until: int | None = None


class AdminOwnerLimitOut(BaseModel):
    metric: str
    value: int | None
    until: int | None


# --- команды ------------------------------------------------------------------------------
class AdminCommandOut(BaseModel):
    module: str
    group: str
    hidden: bool
    disabled: bool
    reason: str | None
    badge: Literal["new", "beta"] | None
    description: dict[str, str]


class AdminCommandIn(BaseModel):
    hidden: bool = False
    disabled: bool = False
    reason: str | None = Field(default=None, max_length=200)
    badge: Literal["new", "beta"] | None = None
    description: dict[str, str] = Field(default_factory=dict)
    confirm: bool = False


# --- платежи, промокоды, рефералы ----------------------------------------------------------
class AdminPaymentOut(BaseModel):
    id: int
    charge_id: str
    owner_id: int
    plan: str
    period: str
    days: int
    amount: int
    kind: str
    status: str
    created_at: int


class AdminPaymentLine(BaseModel):
    plan: str
    period: str
    status: str
    n: int
    stars: int


class AdminPaymentsSummaryOut(BaseModel):
    stars_paid: int
    stars_refunded: int
    count_paid: int
    count_refunded: int
    payers: int
    by_plan: list[AdminPaymentLine]


class AdminRefundOut(BaseModel):
    result: Literal["ok", "not_found", "already", "failed"]


class AdminPromoOut(BaseModel):
    code: str
    plan: str
    days: int
    uses_left: int
    used: int
    expires_at: int | None


class AdminPromoIn(BaseModel):
    code: str = Field(min_length=3, max_length=32)
    plan: Literal["pro", "max"]
    days: int = Field(ge=1, le=3650)
    uses: int = Field(ge=1, le=100000)
    valid_days: int | None = Field(default=None, ge=1, le=3650)


class AdminReferrerOut(BaseModel):
    referrer_id: int
    invited: int
    activated: int
    rewarded: int


class AdminCountOut(BaseModel):
    count: int


# --- статистика ---------------------------------------------------------------------------
class AdminDayPoint(BaseModel):
    day: str
    dau: int
    new: int


class AdminRetention(BaseModel):
    d1: float | None
    d7: float | None
    d30: float | None


class AdminActivityOut(BaseModel):
    dau: int
    wau: int
    mau: int
    series: list[AdminDayPoint]
    retention: AdminRetention


class AdminFunnelOut(BaseModel):
    started: int
    connected: int
    caught: int
    paid: int


class AdminNamedCount(BaseModel):
    name: str
    count: int


class AdminConnectionsOut(BaseModel):
    business: int
    userbot: int
    mirrors: int


class AdminArchiveTotals(BaseModel):
    entries: int
    media_bytes: int


class AdminBreakdownOut(BaseModel):
    sources: list[AdminNamedCount]
    locales: list[AdminNamedCount]
    timezones: list[AdminNamedCount]
    users: int
    connections: AdminConnectionsOut
    archive: AdminArchiveTotals


class AdminCommandStat(BaseModel):
    command: str
    count: int
    errors: int


class AdminStatsOut(BaseModel):
    days: int
    activity: AdminActivityOut
    funnel: AdminFunnelOut
    breakdown: AdminBreakdownOut
    commands: list[AdminCommandStat]
    money: AdminPaymentsSummaryOut


# --- здоровье -----------------------------------------------------------------------------
class AdminDbTable(BaseModel):
    name: str
    bytes: int


class AdminDbOut(BaseModel):
    bytes: int | None
    tables: list[AdminDbTable]


class AdminVtOut(BaseModel):
    enabled: bool
    used: int
    limit: int
    exhausted: bool


class AdminHealthOut(BaseModel):
    status: Literal["ok", "degraded", "fail"]
    build: str
    migration: int | None
    migration_repo: int
    uptime_s: int
    checks: list[dict[str, Any]]
    last_update_age_s: int | None
    backfill: dict[str, int] | None
    retention: dict[str, dict[str, Any]]
    env: dict[str, bool]
    db: AdminDbOut
    virustotal: AdminVtOut


class AdminToolOut(BaseModel):
    ok: bool
    detail: int | None = None
