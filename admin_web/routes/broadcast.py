"""Массовая рассылка из веб-админки."""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.config import settings
from bot.database import repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/broadcast")


@dataclass
class BroadcastJob:
    id: str
    audience: str
    text: str
    total: int
    sent: int = 0
    failed: int = 0
    done: bool = False
    targets: list[int] = field(default_factory=list)


JOBS: dict[str, BroadcastJob] = {}


async def _run_job(job: BroadcastJob) -> None:
    bot = Bot(token=settings.BOT_TOKEN, default=None)
    try:
        for tg_id in job.targets:
            try:
                await bot.send_message(tg_id, job.text, parse_mode=ParseMode.HTML)
                job.sent += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                try:
                    await bot.send_message(tg_id, job.text, parse_mode=ParseMode.HTML)
                    job.sent += 1
                except Exception:
                    job.failed += 1
            except (TelegramForbiddenError, Exception):
                job.failed += 1
            await asyncio.sleep(0.05)  # ~20 msg/s
    finally:
        await bot.session.close()
        job.done = True


@router.get("", response_class=HTMLResponse)
async def form(request: Request):
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse("broadcast.html", ctx(request, flash=flash, preview=None))


@router.post("/preview", response_class=HTMLResponse)
async def preview(
    request: Request,
    audience: str = Form(...),
    text: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ids = await repo.audience_ids(db, audience)
    return templates.TemplateResponse(
        "broadcast.html",
        ctx(
            request,
            flash=None,
            preview={
                "audience": audience,
                "text": text,
                "total": len(ids),
                "targets": ids,
            },
        ),
    )


@router.post("/send", response_class=HTMLResponse)
async def send(
    request: Request,
    audience: str = Form(...),
    text: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ids = await repo.audience_ids(db, audience)
    if not ids:
        request.session["flash"] = "Аудитория пуста"
        return RedirectResponse("/broadcast", status_code=303)

    job = BroadcastJob(id=uuid.uuid4().hex[:12], audience=audience, text=text, total=len(ids), targets=ids)
    JOBS[job.id] = job
    asyncio.create_task(_run_job(job))
    return RedirectResponse(f"/broadcast/status/{job.id}", status_code=303)


@router.get("/status/{job_id}", response_class=HTMLResponse)
async def status_page(request: Request, job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return templates.TemplateResponse("broadcast_status.html", ctx(request, job=job))


@router.get("/status/{job_id}/progress")
async def progress_api(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(
        {
            "sent": job.sent,
            "failed": job.failed,
            "total": job.total,
            "done": job.done,
            "pct": round(100 * (job.sent + job.failed) / max(1, job.total)),
        }
    )
