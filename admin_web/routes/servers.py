"""Управление VPN-серверами (мульти-сервер)."""
from __future__ import annotations

import asyncio
import ipaddress
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.database.models import Server
from bot.services.amnezia import AmneziaService, get_service, invalidate_service


# Состояние фоновых Provision-задач: {server_id: {"running": bool, "log": str, "ok": bool|None}}
_provision_jobs: dict[int, dict] = {}


async def _background_provision(server_id: int) -> None:
    """Запускает Provision для сервера в фоне. Состояние пишется в _provision_jobs."""
    _provision_jobs[server_id] = {"running": True, "log": "запускаем…", "ok": None}
    try:
        async with AsyncSessionLocal() as session:
            srv = await repo.get_server(session, server_id)
        if not srv:
            _provision_jobs[server_id] = {"running": False, "log": "сервер не найден", "ok": False}
            return
        svc = get_service(srv)
        ok, log_text = await svc.provision()
        _provision_jobs[server_id] = {"running": False, "log": log_text, "ok": ok}
    except Exception as exc:
        logger.exception("background provision failed")
        _provision_jobs[server_id] = {
            "running": False,
            "log": f"Исключение: {exc}",
            "ok": False,
        }

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/servers")


async def _pick_unique_subnet(db: AsyncSession, requested: str | None) -> str:
    """Если запрошенная подсеть не задана/конфликтует — возвращает следующую свободную
    в диапазоне 10.8.0.0/24, 10.9.0.0/24, ..."""
    existing_subnets = {s.awg_subnet for s in await repo.list_servers(db)}
    if requested and requested.strip():
        try:
            ipaddress.ip_network(requested.strip())
            if requested.strip() not in existing_subnets:
                return requested.strip()
        except Exception:
            pass

    # ищем следующую свободную в 10.X.0.0/24
    for octet in range(8, 254):
        candidate = f"10.{octet}.0.0/24"
        if candidate not in existing_subnets:
            return candidate
    return "10.8.0.0/24"  # маловероятно


@router.get("", response_class=HTMLResponse)
async def list_view(request: Request, db: AsyncSession = Depends(get_db)):
    servers = await repo.list_servers(db)
    counts = await repo.count_keys_per_server(db)
    rows = []
    for s in servers:
        rows.append({"server": s, "keys": counts.get(s.id, 0)})

    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "servers_list.html", ctx(request, rows=rows, flash=flash)
    )


@router.post("/create")
async def create(
    request: Request,
    name: str = Form(...),
    host: str = Form(...),
    ssh_port: int = Form(22, ge=1, le=65535),
    ssh_user: str = Form("root"),
    ssh_auth: str = Form("password"),
    ssh_key_path: str = Form(""),
    ssh_password: str = Form(""),
    awg_config_path: str = Form("/etc/amnezia/amneziawg/awg0.conf"),
    awg_interface: str = Form("awg0"),
    awg_endpoint: str = Form(""),
    awg_client_dns: str = Form("1.1.1.1, 1.0.0.1"),
    awg_subnet: str = Form("10.8.0.0/24"),
    is_visible: str = Form(""),
    max_keys: str = Form(""),
    notes: str = Form(""),
    auto_provision: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    if ssh_auth not in ("key", "password"):
        request.session["flash"] = "❌ ssh_auth должен быть key или password"
        return RedirectResponse("/servers", status_code=303)

    if ssh_auth == "key" and not ssh_key_path.strip():
        request.session["flash"] = "❌ Укажи путь к SSH-ключу"
        return RedirectResponse("/servers", status_code=303)
    if ssh_auth == "password" and not ssh_password.strip():
        request.session["flash"] = "❌ Укажи SSH-пароль"
        return RedirectResponse("/servers", status_code=303)

    endpoint = awg_endpoint.strip() or f"{host.strip()}:51820"

    # авто-подбор уникальной подсети
    subnet_final = await _pick_unique_subnet(db, awg_subnet)

    max_keys_int: int | None = None
    if max_keys.strip():
        try:
            max_keys_int = int(max_keys)
            if max_keys_int < 0:
                max_keys_int = None
        except ValueError:
            max_keys_int = None

    srv = await repo.create_server(
        db,
        name=name.strip(),
        host=host.strip(),
        ssh_port=ssh_port,
        ssh_user=ssh_user.strip() or "root",
        ssh_auth=ssh_auth,
        ssh_key_path=(ssh_key_path.strip() or None),
        ssh_password=(ssh_password if ssh_auth == "password" else None),
        awg_config_path=awg_config_path.strip(),
        awg_interface=awg_interface.strip(),
        awg_endpoint=endpoint,
        awg_client_dns=awg_client_dns.strip(),
        awg_subnet=subnet_final,
        is_active=False,
        is_visible=bool(is_visible),
        is_default=False,
        max_keys=max_keys_int,
        notes=notes.strip() or None,
    )
    # Auto-provision in background — request returns instantly, Provision крутится сам
    if auto_provision:
        srv.is_active = True
        await db.commit()
        srv_id = srv.id
        asyncio.create_task(_background_provision(srv_id))
        request.session["flash"] = (
            f"✅ Сервер «{srv.name}» добавлен. "
            "🚀 Provision запущен в фоне — обновляй страницу через 1-2 минуты."
        )
    else:
        request.session["flash"] = (
            f"✅ Сервер «{srv.name}» добавлен (подсеть {subnet_final}). "
            "Жми «🚀 Provision» или «📋 Manual setup»."
        )
    return RedirectResponse(f"/servers/{srv.id}", status_code=303)


@router.get("/{server_id}", response_class=HTMLResponse)
async def detail(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404, "server not found")
    counts = await repo.count_keys_per_server(db)
    test_result = request.session.pop("test_result", None)
    install_log = request.session.pop("install_log", None)
    flash = request.session.pop("flash", None)
    job = _provision_jobs.get(server_id)
    return templates.TemplateResponse(
        "servers_detail.html",
        ctx(
            request,
            srv=srv,
            keys_count=counts.get(srv.id, 0),
            test_result=test_result,
            install_log=install_log,
            flash=flash,
            provision_job=job,
        ),
    )


@router.post("/{server_id}/save")
async def save(
    server_id: int,
    request: Request,
    name: str = Form(...),
    host: str = Form(...),
    ssh_port: int = Form(22),
    ssh_user: str = Form("root"),
    ssh_auth: str = Form("password"),
    ssh_key_path: str = Form(""),
    ssh_password: str = Form(""),
    awg_config_path: str = Form(...),
    awg_interface: str = Form(...),
    awg_endpoint: str = Form(...),
    awg_client_dns: str = Form(...),
    awg_subnet: str = Form(...),
    is_visible: str = Form(""),
    max_keys: str = Form(""),
    notes: str = Form(""),
    auto_provision: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)

    srv.name = name.strip()
    srv.host = host.strip()
    srv.ssh_port = ssh_port
    srv.ssh_user = ssh_user.strip() or "root"
    srv.ssh_auth = ssh_auth if ssh_auth in ("key", "password") else "password"
    srv.ssh_key_path = ssh_key_path.strip() or None
    # пароль обновляем только если ввели новый
    if ssh_password.strip() and ssh_password.strip() != "********":
        srv.ssh_password = ssh_password
    srv.awg_config_path = awg_config_path.strip()
    srv.awg_interface = awg_interface.strip()
    srv.awg_endpoint = awg_endpoint.strip()
    srv.awg_client_dns = awg_client_dns.strip()
    srv.awg_subnet = awg_subnet.strip()
    srv.is_visible = bool(is_visible)
    srv.notes = notes.strip() or None
    if max_keys.strip():
        try:
            n = int(max_keys)
            srv.max_keys = n if n >= 0 else None
        except ValueError:
            pass
    else:
        srv.max_keys = None

    await db.commit()
    invalidate_service(server_id)
    request.session["flash"] = "✅ Сохранено"
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.post("/{server_id}/toggle_active")
async def toggle_active(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)
    srv.is_active = not srv.is_active
    await db.commit()
    request.session["flash"] = (
        "✅ Сервер включён в работу" if srv.is_active else "⏸ Сервер отключён"
    )
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.post("/{server_id}/set_default")
async def set_default_action(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    ok = await repo.set_default_server(db, server_id)
    request.session["flash"] = "✅ Сделан default" if ok else "❌ Не удалось"
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.post("/{server_id}/test")
async def test_connection(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)
    svc = get_service(srv)
    try:
        result = await svc.test_connection()
    except Exception as exc:
        result = {"error": str(exc)}
    request.session["test_result"] = result
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.post("/{server_id}/install_awg")
async def install_awg(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)
    svc = get_service(srv)
    try:
        ok, log_text = await svc.install_amneziawg()
    except Exception as exc:
        ok, log_text = False, f"Исключение: {exc}"
    request.session["install_log"] = {"ok": ok, "log": log_text, "title": "Install AmneziaWG"}
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.post("/{server_id}/provision")
async def provision(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Запускает Provision в фоне. Запрос возвращается мгновенно, прогресс
    смотри обновлением страницы (или в journalctl -u vpn-admin -f)."""
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)

    job = _provision_jobs.get(server_id)
    if job and job.get("running"):
        request.session["flash"] = "⚙️ Provision уже идёт в фоне. Обнови страницу через минуту."
        return RedirectResponse(f"/servers/{server_id}", status_code=303)

    asyncio.create_task(_background_provision(server_id))
    request.session["flash"] = (
        "🚀 Provision запущен в фоне. Идёт установка + настройка AmneziaWG. "
        "Обновляй страницу или смотри логи. Обычно 1-2 мин (после прибивания cloud-init)."
    )
    return RedirectResponse(f"/servers/{server_id}", status_code=303)


@router.get("/{server_id}/provision_status", response_class=HTMLResponse)
async def provision_status(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """JSON-эндпойнт со статусом фонового Provision (для polling из браузера)."""
    job = _provision_jobs.get(server_id)
    if not job:
        return HTMLResponse('{"running": false, "log": "", "ok": null}')
    import json as _json
    return HTMLResponse(_json.dumps(job, ensure_ascii=False))


@router.post("/{server_id}/delete")
async def delete(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    ok = await repo.delete_server(db, server_id)
    if not ok:
        request.session["flash"] = "❌ Сервер нельзя удалить — на нём есть ключи. Сначала перенеси/отключи их."
        return RedirectResponse(f"/servers/{server_id}", status_code=303)
    invalidate_service(server_id)
    request.session["flash"] = "🗑 Сервер удалён"
    return RedirectResponse("/servers", status_code=303)


@router.get("/{server_id}/manual", response_class=HTMLResponse)
async def manual_setup(server_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Показывает готовые shell-команды для ручной настройки этого сервера."""
    srv = await repo.get_server(db, server_id)
    if not srv:
        raise HTTPException(404)

    # вычисляем серверный IP внутри подсети — первый хост (.1)
    try:
        net = ipaddress.ip_network(srv.awg_subnet or "10.8.0.0/24")
        server_addr = f"{next(net.hosts())}/{net.prefixlen}"
    except Exception:
        server_addr = "10.8.0.1/24"

    # порт из endpoint
    try:
        listen_port = int((srv.awg_endpoint or "").rsplit(":", 1)[-1])
    except Exception:
        listen_port = 51820

    return templates.TemplateResponse(
        "servers_manual.html",
        ctx(
            request,
            srv=srv,
            server_addr=server_addr,
            listen_port=listen_port,
        ),
    )
