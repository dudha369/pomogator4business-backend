"""Экраны рассылок в боте: тексты и клавиатуры (без обработчиков)."""

from html import escape

from aiogram.types import InlineKeyboardButton, WebAppInfo

from app.features.admin.roles import can
from app.features.admin.screens import button, markup
from app.features.broadcast import texts
from app.platform.i18n import t
from app.platform.telegram.buttons import button as icon_button
from config import settings

STATUS_ICON = {
    "draft": "📝",
    "scheduled": "⏰",
    "running": "▶️",
    "paused": "⏸",
    "done": "✅",
    "cancelled": "⛔",
}
LANGS = ("ru", "en", "uk")
PLANS = ("free", "pro", "max")
SAMPLES = (None, 5, 10, 25, 50)


def err_text(loc: str, reason: str) -> str:
    base = reason.split(":")[0]
    if base.startswith("status_"):
        return t("bc.err.status", loc)
    if base == "telegram":
        return t("bc.err.telegram", loc, detail=escape(reason[9:]))
    key = f"bc.err.{base}"
    text = t(key, loc)
    return text if text != key else t("bc.err.generic", loc)


def app_row(loc: str, tab: str = "broadcasts") -> list[InlineKeyboardButton]:
    if not settings.WEBAPP_URL:
        return []
    url = f"{settings.WEBAPP_URL.rstrip('/')}/admin?tab={tab}"
    return [
        icon_button(
            t("bc.btn.webapp", loc),
            "app",
            web_app=WebAppInfo(url=url),
        )
    ]


def home(rows: list[dict], role: str, loc: str):
    lines = [t("bc.home", loc)]
    kb = []
    for r in rows:
        icon = "🧪" if r["dry_run"] else STATUS_ICON.get(r["status"], "•")
        label = f"{icon} #{r['id']} {r['title'] or '—'} · {r['sent']}/{r['total']}"
        kb.append([button(label[:60], f"adm:b:v:{r['id']}")])
    if not rows:
        lines.append(t("bc.home.empty", loc))
    if can(role, "broadcast"):
        kb.append([button(t("bc.btn.new", loc), "adm:b:new")])
        kb.append([button(t("bc.btn.announce", loc), "adm:b:an")])
    web = app_row(loc)
    if web:
        kb.append(web)
    kb.append([button(t("adm.btn.back", loc), "adm:main")])
    return "\n".join(lines), markup(*kb)


def new_format(loc: str):
    return t("bc.new", loc), markup(
        [button(t("bc.fmt.classic", loc), "adm:b:n:classic")],
        [button(t("bc.fmt.rich", loc), "adm:b:n:rich")],
        [button(t("adm.btn.back", loc), "adm:b")],
    )


def editor(d: dict, loc: str):
    body, fmt = d["body"], d["fmt"]
    if fmt == "classic":
        media = (body.get("media") or {}).get("type")
        content = t(
            "bc.ed.classic",
            loc,
            n=len(body.get("text", "")),
            media=t(f"bc.media.{media}", loc) if media else "—",
        )
    else:
        kinds = [b["t"] for b in body.get("blocks", [])]
        content = t("bc.ed.rich", loc, n=len(kinds), kinds=", ".join(kinds) or "—")
    text = t(
        "bc.ed",
        loc,
        id=d.get("id") or "—",
        fmt=t(f"bc.fmt.{fmt}", loc),
        content=content,
        buttons=sum(len(r) for r in d["buttons"]),
        seg=texts.segment_line(d["seg"], loc),
    )
    top = (
        [
            button(t("bc.btn.text", loc), "adm:b:tx"),
            button(t("bc.btn.media", loc), "adm:b:md"),
        ]
        if fmt == "classic"
        else [
            button(t("bc.btn.block", loc), "adm:b:ab"),
            button(t("bc.btn.unblock", loc), "adm:b:rb"),
        ]
    )
    return text, markup(
        top,
        [
            button(t("bc.btn.buttons", loc), "adm:b:bt"),
            button(t("bc.btn.seg", loc), "adm:b:sg"),
        ],
        [
            button(t("bc.btn.preview", loc), "adm:b:pv"),
            button(t("bc.btn.test", loc), "adm:b:ts"),
        ],
        [
            button(t("bc.btn.dry", loc), "adm:b:dr"),
            button(t("bc.btn.go", loc), "adm:b:go"),
        ],
        [
            button(t("bc.btn.save", loc), "adm:b:sv"),
            button(t("adm.btn.back", loc), "adm:b"),
        ],
    )


def _tick(on: bool, label: str) -> str:
    return ("✅ " if on else "▫️ ") + label


def segment(seg: dict, loc: str):
    mode = seg.get("mode", "filter")
    kb = [
        [
            button(_tick(mode == m, t(f"bc.seg.mode.{m}", loc)), f"adm:b:sm:{m}")
            for m in ("all", "filter", "list")
        ],
        [
            button(_tick(c in seg.get("languages", []), c), f"adm:b:sl:{c}")
            for c in LANGS
        ],
        [button(_tick(p in seg.get("plans", []), p), f"adm:b:sp:{p}") for p in PLANS],
        [
            button(
                _tick(seg.get("active_days") == 7, t("bc.btn.active7", loc)),
                "adm:b:sa:a7",
            ),
            button(
                _tick(seg.get("inactive_days") == 30, t("bc.btn.inactive30", loc)),
                "adm:b:sa:i30",
            ),
        ],
        [
            button(
                _tick(seg.get("connected") is True, t("bc.btn.conn", loc)), "adm:b:sc:1"
            ),
            button(
                _tick(seg.get("connected") is False, t("bc.btn.noconn", loc)),
                "adm:b:sc:0",
            ),
        ],
        [button(_tick(bool(seg.get("promo")), t("bc.btn.promo", loc)), "adm:b:sr")],
        [
            button(
                t(
                    "bc.btn.sample",
                    loc,
                    v=seg.get("sample_percent") or t("bc.off", loc),
                ),
                "adm:b:ss",
            )
        ],
        [
            button(t("bc.btn.include", loc), "adm:b:si"),
            button(t("bc.btn.exclude", loc), "adm:b:sx"),
        ],
        [button(t("bc.btn.reset_lists", loc), "adm:b:sz")],
        [
            button(t("bc.btn.preview", loc), "adm:b:pv"),
            button(t("adm.btn.back", loc), "adm:b:ed"),
        ],
    ]
    web = app_row(loc)
    if web:
        kb.insert(-1, web)
    return t("bc.seg.screen", loc, seg=texts.segment_line(seg, loc)), markup(*kb)


def card(rep: dict, seg: dict, role: str, loc: str):
    text = (
        texts.report(rep, loc)
        + "\n"
        + t("bc.seg.line", loc, seg=texts.segment_line(seg, loc))
    )
    i, st = rep["id"], rep["status"]
    kb: list[list[InlineKeyboardButton]] = []
    if can(role, "broadcast"):
        if st == "running":
            kb.append([button(t("bc.btn.pause", loc), f"adm:b:pa:{i}")])
        if st == "paused":
            kb.append([button(t("bc.btn.resume", loc), f"adm:b:rs:{i}")])
        if st in ("running", "paused", "scheduled"):
            kb.append([button(t("bc.btn.cancel", loc), f"adm:b:cx:{i}")])
        if st == "draft":
            kb.append(
                [
                    button(t("bc.btn.edit", loc), f"adm:b:ld:{i}"),
                    button(t("bc.btn.delete", loc), f"adm:b:dl:{i}"),
                ]
            )
        if st in ("done", "paused") and rep["failed"]:
            kb.append(
                [button(t("bc.btn.retry", loc, n=rep["failed"]), f"adm:b:rt:{i}")]
            )
    kb.append([button(t("bc.btn.refresh", loc), f"adm:b:v:{i}")])
    kb.append([button(t("adm.btn.back", loc), "adm:b")])
    return text, markup(*kb)


def confirm_start(info: dict, d: dict, loc: str):
    text = (
        t("bc.go.confirm", loc, n=info["count"], seg=texts.segment_line(d["seg"], loc))
        + "\n\n"
    )
    text += texts.preview_text({**info, "sample": info["sample"][:5]}, loc)
    i = d["id"]
    return text, markup(
        [button(t("bc.go.now", loc), f"adm:b:g2:{i}:0")],
        [
            button(t("bc.go.h1", loc), f"adm:b:g2:{i}:1"),
            button(t("bc.go.h3", loc), f"adm:b:g2:{i}:3"),
            button(t("bc.go.h24", loc), f"adm:b:g2:{i}:24"),
        ],
        [button(t("adm.btn.cancel", loc), "adm:b:ed")],
    )


def confirm_cancel(i: int, loc: str):
    return t("bc.cx.confirm", loc), markup(
        [button(t("bc.btn.cancel_yes", loc), f"adm:b:cx2:{i}")],
        [button(t("adm.btn.cancel", loc), f"adm:b:v:{i}")],
    )


def block_menu(loc: str):
    return t("bc.block.pick", loc), markup(
        [
            button(t("bc.block.text", loc), "adm:b:ab:text"),
            button(t("bc.block.quote", loc), "adm:b:ab:quote"),
        ],
        [
            button(t("bc.block.details", loc), "adm:b:ab:details"),
            button(t("bc.block.footer", loc), "adm:b:ab:footer"),
        ],
        [button(t("bc.block.media", loc), "adm:b:ab:media")],
        [button(t("adm.btn.back", loc), "adm:b:ed")],
    )


def announce(raw: dict | None, active: bool, loc: str):
    if raw and raw.get("texts"):
        from app.features.broadcast import announce as ann

        until = (
            texts.when(raw.get("until"), loc)
            if raw.get("until")
            else t("bc.an.no_until", loc)
        )
        body = t(
            "bc.an.current",
            loc,
            text=escape(ann.pick(raw, loc)),
            until=until,
            state=t("bc.an.on" if active else "bc.an.off", loc),
        )
    else:
        body = t("bc.an.none", loc)
    kb = [[button(t("bc.an.btn.set", loc), "adm:b:ans")]]
    if raw and raw.get("texts"):
        kb.append([button(t("bc.an.btn.clear", loc), "adm:b:anc")])
    kb.append([button(t("adm.btn.back", loc), "adm:b")])
    return body, markup(*kb)


def announce_until(loc: str):
    return t("bc.an.until", loc), markup(
        [
            button(t("bc.an.d1", loc), "adm:b:anu:1"),
            button(t("bc.an.d3", loc), "adm:b:anu:3"),
            button(t("bc.an.d7", loc), "adm:b:anu:7"),
        ],
        [button(t("bc.an.d0", loc), "adm:b:anu:0")],
        [button(t("adm.btn.cancel", loc), "adm:b:an")],
    )


def back_markup(loc: str, to: str = "adm:b:ed"):
    return markup([button(t("adm.btn.back", loc), to)])
