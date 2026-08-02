"""Family-member identity.

Tailscale is the security perimeter; this layer exists to put a name on the
audit log. Two modes: "none" (every request acts as "family") and "pin"
(pick your name + shared family PIN → signed session cookie).
"""
import secrets

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..config import Settings
from ..schemas import LoginRequest

SESSION_COOKIE = "hestia_session"
SESSION_MAX_AGE = 90 * 24 * 3600


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret, salt="hestia-session")


def _read_session(settings: Settings, cookie: str | None) -> str | None:
    if not cookie:
        return None
    try:
        data = _serializer(settings).loads(cookie, max_age=SESSION_MAX_AGE)
        return data.get("name")
    except BadSignature:
        return None


def user_from_cookies(settings: Settings, cookies: dict) -> str | None:
    """Resolved family-member name, or None if unauthenticated."""
    if settings.auth_mode == "none":
        return "family"
    name = _read_session(settings, cookies.get(SESSION_COOKIE))
    if name and name in settings.family:
        return name
    return None


def current_user(request: Request) -> str:
    settings: Settings = request.app.state.ctx.settings
    name = user_from_cookies(settings, request.cookies)
    if name is None:
        raise HTTPException(401, "sign in required")
    return name


def ws_user(websocket: WebSocket) -> str | None:
    settings: Settings = websocket.app.state.ctx.settings
    return user_from_cookies(settings, websocket.cookies)


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me")
def me(request: Request):
    settings: Settings = request.app.state.ctx.settings
    name = user_from_cookies(settings, request.cookies)
    return {"auth_mode": settings.auth_mode, "name": name,
            "family": settings.family, "signed_in": name is not None}


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    settings: Settings = request.app.state.ctx.settings
    if settings.auth_mode == "none":
        return {"name": "family", "signed_in": True}
    if not settings.family_pin or not secrets.compare_digest(body.pin, settings.family_pin):
        raise HTTPException(401, "wrong PIN")
    if body.name not in settings.family:
        raise HTTPException(401, "unknown family member")
    token = _serializer(settings).dumps({"name": body.name})
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE,
                        httponly=True, samesite="lax")
    return {"name": body.name, "signed_in": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"signed_in": False}
