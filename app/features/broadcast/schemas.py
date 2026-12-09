"""Схемы REST рассылок. Префикс `Broadcast`/`Announcement` — имена схем в OpenAPI уникальны."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class BroadcastIn(BaseModel):
    title: str = ""
    format: Literal["classic", "rich"]
    body: dict[str, Any]
    buttons: list[list[dict[str, Any]]] = Field(default_factory=list)
    segment: dict[str, Any] = Field(default_factory=lambda: {"mode": "all"})


class BroadcastPatchIn(BaseModel):
    title: str | None = None
    format: Literal["classic", "rich"] | None = None
    body: dict[str, Any] | None = None
    buttons: list[list[dict[str, Any]]] | None = None
    segment: dict[str, Any] | None = None


class BroadcastIdOut(BaseModel):
    id: int


class BroadcastRowOut(BaseModel):
    id: int
    title: str
    format: str
    status: str
    dry_run: bool
    total: int
    sent: int
    blocked: int
    failed: int
    created_at: datetime
    scheduled_at: int | None


class BroadcastButtonStatOut(BaseModel):
    n: int
    text: str
    kind: str
    clicks: int


class BroadcastReportOut(BaseModel):
    id: int
    title: str
    format: str
    status: str
    dry_run: bool
    total: int
    sent: int
    blocked: int
    failed: int
    skipped: int
    pending: int
    rich_fallback: int
    pause_reason: str | None
    created_by: int
    created_at: datetime
    scheduled_at: int | None
    started_at: datetime | None
    finished_at: datetime | None
    eta_seconds: int
    buttons: list[BroadcastButtonStatOut]
    would_send: int | None


class BroadcastDetailOut(BaseModel):
    id: int
    title: str
    format: str
    body: dict[str, Any]
    buttons: list[list[dict[str, Any]]]
    segment: dict[str, Any]
    status: str
    dry_run: bool
    scheduled_at: int | None
    report: BroadcastReportOut


class BroadcastRecipientOut(BaseModel):
    user_id: int
    username: str | None
    name: str | None
    language: str


class BroadcastPreviewIn(BaseModel):
    segment: dict[str, Any] | None = None


class BroadcastPreviewOut(BaseModel):
    count: int
    by_language: dict[str, int]
    by_plan: dict[str, int]
    auto_excluded: dict[str, int]
    manual_excluded: int
    sampled_out: int
    sample: list[BroadcastRecipientOut]


class BroadcastStartIn(BaseModel):
    confirm: bool = False
    scheduled_at: int | None = None


class BroadcastConfirmIn(BaseModel):
    confirm: bool = False


class BroadcastDryRunOut(BaseModel):
    id: int
    would_send: int


class BroadcastTestOut(BaseModel):
    outcome: str


class BroadcastResolveIn(BaseModel):
    tokens: list[str] = Field(max_length=5000)


class BroadcastResolveOut(BaseModel):
    ids: list[int]
    unknown: list[str]


class BroadcastMediaOut(BaseModel):
    type: str
    file_id: str
    name: str | None
    size: int | None


class BroadcastCountOut(BaseModel):
    count: int


class AnnouncementIn(BaseModel):
    texts: dict[str, str]
    until: int | None = None
    starts_at: int | None = None


class AnnouncementOut(BaseModel):
    texts: dict[str, str]
    until: int | None
    starts_at: int | None
    active: bool
