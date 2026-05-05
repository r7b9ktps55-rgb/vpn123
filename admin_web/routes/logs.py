"""Просмотр логов systemd."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from admin_web.deps import ctx, templates

router = APIRouter(prefix="/logs")


async def _journalctl(unit: str, lines: int) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            "journalctl",
            "-u",
            unit,
            "-n",
            str(lines),
            "--no-pager",
            "-o",
            "short-iso",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        if proc.returncode != 0:
            return (err or b"").decode("utf-8", errors="replace") or "(no output)"
        return out.decode("utf-8", errors="replace")
    except FileNotFoundError:
        return "journalctl недоступен в этом окружении"
    except Exception as e:
        return f"error: {e}"


@router.get("", response_class=HTMLResponse)
async def view(
    request: Request,
    unit: str = Query("vpn-bot"),
    lines: int = Query(200, ge=10, le=2000),
):
    text = await _journalctl(unit, lines)
    return templates.TemplateResponse(
        "logs.html",
        ctx(request, unit=unit, lines=lines, text=text),
    )


@router.get("/raw", response_class=PlainTextResponse)
async def raw(unit: str = Query("vpn-bot"), lines: int = Query(200, ge=10, le=2000)):
    return await _journalctl(unit, lines)
