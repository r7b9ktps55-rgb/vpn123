"""Общие зависимости FastAPI."""
from __future__ import annotations

from typing import AsyncIterator

from fastapi import Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.db import AsyncSessionLocal

from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


async def get_db() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session


def ctx(request: Request, **kwargs) -> dict:
    """Базовый контекст для шаблонов."""
    base = {
        "request": request,
        "user": request.session.get("user"),
        "path": request.url.path,
    }
    base.update(kwargs)
    return base
