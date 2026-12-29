"""REST входа из браузера. Два первых эндпоинта без авторизации, поэтому с лимитами."""

import base64
import io

import qrcode
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.features.admin import flags
from app.features.security import limiter
from app.features.weblogin import service
from app.platform.api.deps import require_user
from app.platform.api.errors import ApiErrorCode, api_error

router = APIRouter(prefix="/api/web")


class WebLoginOut(BaseModel):
    url: str  # ссылка на бота
    qr: str  # та же ссылка картинкой, data URI
    secret: str  # остаётся в браузере
    code: str
    expires_in: int


class WebPollIn(BaseModel):
    secret: str


class WebPollOut(BaseModel):
    token: str | None


class WebSessionOut(BaseModel):
    user_agent: str
    created_at: int
    last_used: int


async def _guard(request: Request, scope: str, per_ip: int) -> None:
    if not await flags.globally_on("web_login"):
        raise api_error(403, ApiErrorCode.feature_disabled)
    # X-Forwarded-For подделывается, поэтому есть и общий потолок
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = ip or (request.client.host if request.client else "")
    retry = limiter.hit(f"{scope}:{ip}", 0, per_ip) or limiter.hit(
        scope, 0, per_ip * 10
    )
    if retry is not None:
        raise api_error(429, ApiErrorCode.rate_limited, retry_after=retry)


def _qr(url: str) -> str:
    buffer = io.BytesIO()
    qrcode.make(url).save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


@router.post("/login", response_model=WebLoginOut)
async def start_web_login(request: Request):
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    await _guard(request, "weblogin", 10)
    me = await bot.me()
    link, secret, code = await service.start(request.headers.get("user-agent", ""))
    url = f"https://t.me/{me.username}?start=login_{link}"
    return WebLoginOut(
        url=url, qr=_qr(url), secret=secret, code=code, expires_in=service.LOGIN_TTL
    )


@router.post("/login/poll", response_model=WebPollOut)
async def poll_web_login(payload: WebPollIn, request: Request):
    await _guard(request, "webpoll", 120)
    return WebPollOut(token=await service.exchange(payload.secret))


@router.get("/sessions", response_model=list[WebSessionOut])
async def list_web_sessions(user: dict = Depends(require_user)):
    return [
        WebSessionOut(
            user_agent=s.user_agent, created_at=s.created_at, last_used=s.last_used
        )
        for s in await service.sessions(user["id"])
    ]


class WebRevokeOut(BaseModel):
    removed: int


@router.delete("/sessions", response_model=WebRevokeOut)
async def revoke_web_sessions(user: dict = Depends(require_user)):
    return WebRevokeOut(removed=await service.revoke_all(user["id"]))
