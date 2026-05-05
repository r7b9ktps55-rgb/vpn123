"""Страница сервера: метрики, пиры, рестарт."""
from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, PlainTextResponse

from admin_web.deps import ctx, templates
from bot.services.server_stats import awg_show_raw, collect_stats, restart_amnezia

router = APIRouter(prefix="/server")


def _parse_peers(awg_text: str) -> list[dict]:
    """Разбирает вывод 'awg show' в структурированный список пиров."""
    peers = []
    cur: dict | None = None
    for line in awg_text.splitlines():
        line = line.rstrip()
        if line.startswith("peer: "):
            if cur:
                peers.append(cur)
            cur = {"pub": line[len("peer: "):].strip(), "endpoint": "", "handshake": "", "rx": "", "tx": "", "allowed": ""}
        elif cur is None:
            continue
        else:
            s = line.strip()
            if s.startswith("endpoint:"):
                cur["endpoint"] = s.split(":", 1)[1].strip()
            elif s.startswith("latest handshake:"):
                cur["handshake"] = s.split(":", 1)[1].strip()
            elif s.startswith("transfer:"):
                m = re.match(r"transfer:\s*([^,]+)\s*received,\s*(.+?)\s*sent", s)
                if m:
                    cur["rx"] = m.group(1).strip()
                    cur["tx"] = m.group(2).strip()
            elif s.startswith("allowed ips:"):
                cur["allowed"] = s.split(":", 1)[1].strip()
    if cur:
        peers.append(cur)
    return peers


@router.get("", response_class=HTMLResponse)
async def server_view(request: Request):
    try:
        stats = await collect_stats()
    except Exception as e:
        stats = None
    try:
        awg_text = await awg_show_raw()
    except Exception:
        awg_text = ""
    peers = _parse_peers(awg_text)
    return templates.TemplateResponse(
        "server.html",
        ctx(request, stats=stats, peers=peers, awg_text=awg_text),
    )


@router.post("/restart")
async def restart(request: Request):
    ok, msg = await restart_amnezia()
    request.session["flash"] = ("AmneziaWG перезапущен" if ok else f"Ошибка: {msg}")
    return RedirectResponse("/server", status_code=303)


@router.get("/awg-raw", response_class=PlainTextResponse)
async def awg_raw():
    try:
        return await awg_show_raw()
    except Exception as e:
        return f"error: {e}"
