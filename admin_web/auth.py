"""Аутентификация: middleware-редиректы, login-проверка и 2FA (TOTP)."""
from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timezone

import pyotp
from fastapi import Request
from fastapi.responses import RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from bot.config import settings

PUBLIC_PATHS = {"/login", "/logout", "/static", "/healthz", "/favicon.ico"}


def is_public(path: str) -> bool:
    for p in PUBLIC_PATHS:
        if path == p or path.startswith(p + "/"):
            return True
    return False


class LoginRequiredMiddleware(BaseHTTPMiddleware):
    """Перенаправляет неавторизованных на /login."""

    async def dispatch(self, request: Request, call_next):
        if is_public(request.url.path):
            return await call_next(request)
        if not request.session.get("user"):
            return RedirectResponse("/login", status_code=303)
        return await call_next(request)


def verify_password(username: str, password: str) -> bool:
    expected_user = settings.ADMIN_WEB_USER.strip()
    expected_pass = settings.ADMIN_WEB_PASSWORD
    if not expected_pass:
        return False
    return (
        hmac.compare_digest(username.strip(), expected_user)
        and hmac.compare_digest(password, expected_pass)
    )


def is_totp_enabled() -> bool:
    """2FA включена, если в .env задан ADMIN_WEB_TOTP_SECRET."""
    return bool((settings.ADMIN_WEB_TOTP_SECRET or "").strip())


def verify_totp(code: str) -> bool:
    """Проверка одноразового кода. Если 2FA выключена — всегда True."""
    secret = (settings.ADMIN_WEB_TOTP_SECRET or "").strip()
    if not secret:
        return True
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    try:
        totp = pyotp.TOTP(secret)
        # valid_window=1 → допускаем код из соседнего 30-сек окна (часы могут чуть плыть)
        return bool(totp.verify(code, valid_window=1))
    except Exception:
        return False


def login_user(request: Request, username: str) -> None:
    request.session["user"] = username
    request.session["logged_at"] = datetime.now(tz=timezone.utc).isoformat()
    request.session["csrf"] = secrets.token_urlsafe(24)


def logout_user(request: Request) -> None:
    request.session.clear()
