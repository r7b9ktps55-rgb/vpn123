"""FastAPI entrypoint для веб-админки."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from bot.config import settings
from bot.database.db import init_db

from admin_web.auth import LoginRequiredMiddleware
from admin_web.deps import templates
from admin_web.routes import (
    auth as r_auth,
    broadcast as r_broadcast,
    database as r_database,
    dashboard as r_dashboard,
    logs as r_logs,
    payments as r_payments,
    promos as r_promos,
    server as r_server,
    servers as r_servers,
    tariffs as r_tariffs,
    users as r_users,
)

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("admin_web")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    logger.info("admin web started on %s:%s", settings.ADMIN_WEB_HOST, settings.ADMIN_WEB_PORT)
    yield


app = FastAPI(title="VPN Admin", lifespan=lifespan, docs_url=None, redoc_url=None)

# Порядок миддлваров: add_middleware применяется в обратном порядке,
# то есть последний добавленный — внешний. Чтобы LoginRequired видел session,
# SessionMiddleware должен быть добавлен ПОСЛЕ него.
app.add_middleware(LoginRequiredMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.ADMIN_WEB_SECRET_KEY,
    session_cookie="vpnadm",
    same_site="lax",
    https_only=False,  # если за nginx+TLS — можно True
    max_age=60 * 60 * 24 * 7,  # 7 дней
)

# static
STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# routers
app.include_router(r_auth.router)
app.include_router(r_dashboard.router)
app.include_router(r_users.router)
app.include_router(r_payments.router)
app.include_router(r_server.router)
app.include_router(r_broadcast.router)
app.include_router(r_tariffs.router)
app.include_router(r_promos.router)
app.include_router(r_servers.router)
app.include_router(r_database.router)
app.include_router(r_logs.router)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return HTMLResponse(
        templates.get_template("404.html").render({"request": request, "path": request.url.path}),
        status_code=404,
    )


def run() -> None:
    uvicorn.run(
        "admin_web.main:app",
        host=settings.ADMIN_WEB_HOST,
        port=settings.ADMIN_WEB_PORT,
        log_level=settings.LOG_LEVEL.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    run()
