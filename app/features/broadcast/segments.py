"""Сегмент получателей: категории, поштучный список, исключения, доля. Без aiogram.

Формула: (фильтры ∪ include) − exclude − автоисключения. Автоисключения (бан, заморозка,
«заблокировал бота»; у рекламной — ещё отказ от рекламы и нет согласия) действуют ВСЕГДА,
в том числе на include, и проверяются заново в момент отправки. Пустой сегмент «всем» не означает: `mode="all"` включается явно.

Читаются только метаданные (`bot_users`, `user_locale`, `owner_plans`, `user_labels`,
`connections`, строки доставки). В памяти держатся только id: для ботов нашего масштаба это
единицы–десятки тысяч, отдельный SQL-конвейер не нужен."""

import time
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from app.features.admin.gate import active_bans, active_freezes
from app.features.admin.models import UserLabel
from app.features.broadcast.models import BroadcastClick, BroadcastDelivery
from app.features.limits.models import OwnerPlan
from app.features.menu.consent import CONSENT_VERSION
from app.features.menu.models import BotUser
from config import settings
from db.models.connection import Connection
from db.models.user_locale import UserLocale

LABELS = ("vip", "beta", "suspicious", "trusted")
PLANS = ("free", "pro", "max")
OUTCOMES = ("sent", "not_sent", "clicked", "not_clicked")


class SegmentError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


class PrevRef(BaseModel):
    id: int
    outcome: Literal["sent", "not_sent", "clicked", "not_clicked"]


class Segment(BaseModel):
    mode: Literal["all", "filter", "list"] = "filter"
    languages: list[str] = Field(default_factory=list, max_length=10)
    plans: list[str] = Field(default_factory=list, max_length=3)
    sources: list[str] = Field(default_factory=list, max_length=20)
    active_days: int | None = Field(default=None, ge=1, le=3650)  # был за N дней
    inactive_days: int | None = Field(default=None, ge=1, le=3650)  # не был N дней
    labels: list[str] = Field(default_factory=list, max_length=4)
    connected: bool | None = None  # есть включённое бизнес-подключение
    prev: PrevRef | None = None  # по итогам прошлой рассылки
    sample_percent: int | None = Field(default=None, ge=1, le=99)
    include: list[int] = Field(default_factory=list, max_length=5000)
    exclude: list[int] = Field(default_factory=list, max_length=5000)
    # рекламная рассылка (задача 42б): без отказавшихся от рекламы и без принявших условия
    # текущей версии; служебная (False) идёт всем, в том числе без согласия
    promo: bool = False

    def has_filters(self) -> bool:
        return any(
            (
                self.languages,
                self.plans,
                self.sources,
                self.active_days,
                self.inactive_days,
                self.labels,
                self.connected is not None,
                self.prev,
            )
        )


def parse(raw: dict | None) -> Segment:
    seg = Segment.model_validate(raw or {})
    if any(p not in PLANS for p in seg.plans):
        raise SegmentError("bad_plan")
    if any(label not in LABELS for label in seg.labels):
        raise SegmentError("bad_label")
    if seg.mode == "filter" and not seg.has_filters() and not seg.include:
        raise SegmentError("empty_segment")  # пустое НЕ значит «всем»
    if seg.mode == "list" and not seg.include:
        raise SegmentError("empty_segment")
    return seg


def sampled(user_id: int, salt: int, percent: int) -> bool:
    """Детерминированная доля: один человек в одной рассылке всегда в одной и той же стороне."""
    return ((user_id ^ (salt * 2654435761)) * 2654435761 % 2**32) % 100 < percent


async def resolve_users(tokens: list[str]) -> tuple[list[int], list[str]]:
    """id и @username из ввода -> (id найденных, нераспознанные). Бот знает только тех,
    кто ему писал (`bot_users`)."""
    ids: list[int] = []
    names: dict[str, str] = {}
    unknown: list[str] = []
    for raw in tokens:
        token = raw.strip().lstrip("@").lower()
        if not token:
            continue
        if token.isdigit():
            ids.append(int(token))
        else:
            names[token] = raw.strip()
    if names:
        rows = await BotUser.filter(username__in=list(names)).values_list(
            "user_id", "username"
        )
        found = {u: i for i, u in rows}
        for name, original in names.items():
            if name in found:
                ids.append(found[name])
            else:
                unknown.append(original)
    known = set(await BotUser.filter(user_id__in=ids).values_list("user_id", flat=True))
    unknown += [str(i) for i in dict.fromkeys(ids) if i not in known]
    return [i for i in dict.fromkeys(ids) if i in known], unknown


async def _matching(seg: Segment) -> set[int]:
    """Кто подходит под категории (до include/exclude/автоисключений)."""
    users = await BotUser.all().values("user_id", "last_seen", "source")
    ids = {u["user_id"] for u in users}
    now = datetime.now(UTC)
    if seg.sources:
        wanted = set(seg.sources)
        ids &= {u["user_id"] for u in users if u["source"] in wanted}
    if seg.active_days:
        cut = now - timedelta(days=seg.active_days)
        ids &= {u["user_id"] for u in users if u["last_seen"] >= cut}
    if seg.inactive_days:
        cut = now - timedelta(days=seg.inactive_days)
        ids &= {u["user_id"] for u in users if u["last_seen"] < cut}
    if seg.languages:
        have = dict(await UserLocale.all().values_list("owner_id", "locale"))
        wanted = set(seg.languages)
        ids = {i for i in ids if have.get(i, "ru") in wanted}  # нет строки — ru
    if seg.plans:
        stamp = time.time()
        paid = {
            o: p
            for o, p, e in await OwnerPlan.all().values_list(
                "owner_id", "plan", "expires_at"
            )
            if e is None or e > stamp
        }
        wanted = set(seg.plans)
        ids = {i for i in ids if paid.get(i, "free") in wanted}
    if seg.labels:
        labelled = set(
            await UserLabel.filter(label__in=seg.labels).values_list(
                "user_id", flat=True
            )
        )
        ids &= labelled
    if seg.connected is not None:
        linked = set(
            await Connection.filter(is_enabled=True).values_list("owner_id", flat=True)
        )
        ids = ids & linked if seg.connected else ids - linked
    if seg.prev:
        ids &= await _prev_set(seg.prev)
    return ids


async def _prev_set(ref: PrevRef) -> set[int]:
    rows = await BroadcastDelivery.filter(broadcast_id=ref.id).values_list(
        "user_id", "status"
    )
    sent = {u for u, s in rows if s == "sent"}
    if ref.outcome == "sent":
        return sent
    if ref.outcome == "not_sent":
        return {u for u, s in rows if s != "sent"}
    clicked = set(
        await BroadcastClick.filter(broadcast_id=ref.id).values_list(
            "user_id", flat=True
        )
    )
    return clicked if ref.outcome == "clicked" else sent - clicked


class Resolution(BaseModel):
    ids: list[int]
    auto_excluded: dict[str, int]  # banned | frozen | blocked
    manual_excluded: int
    sampled_out: int


async def resolve(seg: Segment, *, salt: int = 0) -> Resolution:
    """Итоговый список получателей и сколько отсеяно и почему."""
    if seg.mode == "all":
        picked = set(await BotUser.all().values_list("user_id", flat=True))
    elif seg.mode == "list":
        picked = set(seg.include)
    else:
        picked = await _matching(seg) | set(seg.include)
    manual = len(picked & set(seg.exclude))
    picked -= set(seg.exclude)
    sampled_out = 0
    if seg.sample_percent:
        keep = {u for u in picked if sampled(u, salt, seg.sample_percent)}
        sampled_out, picked = len(picked) - len(keep), keep
    banned, frozen = set(await active_bans()), set(await active_freezes())
    blocked = set(
        await BotUser.filter(bot_blocked_at__not_isnull=True).values_list(
            "user_id", flat=True
        )
    )
    auto = {
        "banned": len(picked & banned),
        "frozen": len(picked & (frozen - banned)),
        "blocked": len(picked & (blocked - banned - frozen)),
    }
    picked -= banned | frozen | blocked
    if seg.promo:
        opted_out, no_consent = await promo_excluded(picked)
        auto["opted_out"] = len(opted_out)
        auto["no_consent"] = len(no_consent - opted_out)
        picked -= opted_out | no_consent
    if len(picked) > settings.BROADCAST_MAX_RECIPIENTS:
        raise SegmentError("too_many")
    return Resolution(
        ids=sorted(picked),
        auto_excluded=auto,
        manual_excluded=manual,
        sampled_out=sampled_out,
    )


async def promo_excluded(ids: set[int]) -> tuple[set[int], set[int]]:
    """Кого нельзя звать рекламой: (отказались, не приняли условия текущей версии)."""
    rows = await BotUser.filter(user_id__in=list(ids)).values_list(
        "user_id", "promo_opt_out_at", "consent_version"
    )
    opted_out = {u for u, opt, _ in rows if opt is not None}
    accepted = {u for u, _, v in rows if (v or 0) >= CONSENT_VERSION}
    return opted_out, set(ids) - accepted


async def preview(seg: Segment, *, salt: int = 0, sample: int = 20) -> dict:
    """Число, разбивка по языкам и планам, первые получатели — для экрана подтверждения."""
    res = await resolve(seg, salt=salt)
    ids = res.ids
    langs = dict(
        await UserLocale.filter(owner_id__in=ids).values_list("owner_id", "locale")
    )
    stamp = time.time()
    plans = {
        o: p
        for o, p, e in await OwnerPlan.filter(owner_id__in=ids).values_list(
            "owner_id", "plan", "expires_at"
        )
        if e is None or e > stamp
    }
    by_lang: dict[str, int] = {}
    by_plan: dict[str, int] = {}
    for uid in ids:
        by_lang[langs.get(uid, "ru")] = by_lang.get(langs.get(uid, "ru"), 0) + 1
        by_plan[plans.get(uid, "free")] = by_plan.get(plans.get(uid, "free"), 0) + 1
    head = await BotUser.filter(user_id__in=ids[:sample]).values(
        "user_id", "username", "name"
    )
    return {
        "count": len(ids),
        "by_language": by_lang,
        "by_plan": by_plan,
        "auto_excluded": res.auto_excluded,
        "manual_excluded": res.manual_excluded,
        "sampled_out": res.sampled_out,
        "sample": [
            {
                "user_id": r["user_id"],
                "username": r["username"],
                "name": r["name"],
                "language": langs.get(r["user_id"], "ru"),
            }
            for r in head
        ],
    }


async def page(seg: Segment, *, salt: int, offset: int, limit: int) -> list[dict]:
    """Постраничный список «Кто получит» (мини-приложение)."""
    ids = (await resolve(seg, salt=salt)).ids[offset : offset + limit]
    langs = dict(
        await UserLocale.filter(owner_id__in=ids).values_list("owner_id", "locale")
    )
    rows = {
        r["user_id"]: r
        for r in await BotUser.filter(user_id__in=ids).values(
            "user_id", "username", "name"
        )
    }
    return [
        {
            "user_id": uid,
            "username": rows[uid]["username"],
            "name": rows[uid]["name"],
            "language": langs.get(uid, "ru"),
        }
        for uid in ids
        if uid in rows
    ]
