"""Логин/логаут (с опциональной 2FA TOTP)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from admin_web.auth import (
    is_totp_enabled,
    login_user,
    logout_user,
    verify_password,
    verify_totp,
)
from admin_web.deps import templates

router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request):
    if request.session.get("user"):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "error": None,
            "totp_enabled": is_totp_enabled(),
        },
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    totp: str = Form(""),
):
    # защита от подбора — минимальная задержка
    await asyncio.sleep(0.3)

    totp_on = is_totp_enabled()

    if not verify_password(username, password):
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "error": "Неверный логин или пароль",
                "totp_enabled": totp_on,
            },
            status_code=401,
        )

    if totp_on and not verify_totp(totp):
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "error": "Неверный код из приложения-аутентификатора",
                "totp_enabled": True,
            },
            status_code=401,
        )

    login_user(request, username)
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
@router.post("/logout")
async def logout(request: Request):
    logout_user(request)
    return RedirectResponse("/login", status_code=303)
