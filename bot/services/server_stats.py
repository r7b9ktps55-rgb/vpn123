"""Метрики VPN-сервера через SSH (для админ-панели).

Работает с любым из зарегистрированных серверов; по умолчанию — default.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.database.models import Server
from bot.services.amnezia import get_service

logger = logging.getLogger(__name__)


@dataclass
class ServerStats:
    uptime: str
    load: str
    mem_used_mb: int
    mem_total_mb: int
    disk_used_pct: int
    disk_used_gb: int
    disk_total_gb: int
    awg_status: str
    awg_peers_total: int
    awg_peers_active: int
    error: str | None = None


async def _resolve_server(server_id: int | None = None) -> Server | None:
    async with AsyncSessionLocal() as session:
        if server_id is not None:
            return await repo.get_server(session, server_id)
        return await repo.get_default_server(session)


async def _run(server: Server, cmd: str) -> str:
    svc = get_service(server)
    rc, out, _ = await svc.ssh.run(cmd, check=False)
    return out.strip() if rc == 0 else ""


async def collect_stats(server_id: int | None = None) -> ServerStats:
    srv = await _resolve_server(server_id)
    if not srv:
        return ServerStats(
            uptime="?", load="?", mem_used_mb=0, mem_total_mb=0,
            disk_used_pct=0, disk_used_gb=0, disk_total_gb=0,
            awg_status="нет серверов", awg_peers_total=0, awg_peers_active=0,
            error="В админке не настроен ни один VPN-сервер",
        )
    try:
        uptime_raw = await _run(srv, "uptime -p")
        load_raw = await _run(srv, "cut -d' ' -f1-3 /proc/loadavg")

        # RAM
        mem_raw = await _run(srv, "free -m | awk 'NR==2{print $2, $3}'")
        mem_total, mem_used = 0, 0
        if mem_raw:
            parts = mem_raw.split()
            if len(parts) >= 2:
                mem_total = int(parts[0])
                mem_used = int(parts[1])

        # Disk /
        disk_raw = await _run(srv, "df -BG / | awk 'NR==2{print $2, $3, $5}'")
        disk_total_gb, disk_used_gb, disk_pct = 0, 0, 0
        if disk_raw:
            parts = disk_raw.split()
            if len(parts) >= 3:
                disk_total_gb = int(parts[0].replace("G", ""))
                disk_used_gb = int(parts[1].replace("G", ""))
                disk_pct = int(parts[2].replace("%", ""))

        # AmneziaWG
        iface = srv.awg_interface
        awg_status_raw = await _run(srv, f"systemctl is-active awg-quick@{iface}")
        awg_info = await _run(srv, f"awg show {iface}")
        peers_total = awg_info.count("peer: ")
        recent_handshakes = re.findall(
            r"latest handshake:\s*(?:(\d+)\s*minute|(\d+)\s*second)", awg_info
        )
        peers_active = 0
        for m, s in recent_handshakes:
            if s or (m and int(m) <= 3):
                peers_active += 1

        return ServerStats(
            uptime=uptime_raw or "?",
            load=load_raw or "?",
            mem_used_mb=mem_used,
            mem_total_mb=mem_total,
            disk_used_pct=disk_pct,
            disk_used_gb=disk_used_gb,
            disk_total_gb=disk_total_gb,
            awg_status=awg_status_raw or "?",
            awg_peers_total=peers_total,
            awg_peers_active=peers_active,
        )
    except Exception as e:
        logger.exception("collect_stats")
        return ServerStats(
            uptime="?", load="?", mem_used_mb=0, mem_total_mb=0,
            disk_used_pct=0, disk_used_gb=0, disk_total_gb=0,
            awg_status="error", awg_peers_total=0, awg_peers_active=0,
            error=str(e),
        )


async def restart_amnezia(server_id: int | None = None) -> tuple[bool, str]:
    srv = await _resolve_server(server_id)
    if not srv:
        return False, "нет VPN-серверов"
    iface = srv.awg_interface
    try:
        svc = get_service(srv)
        rc, out, err = await svc.ssh.run(f"systemctl restart awg-quick@{iface}", check=False)
        if rc != 0:
            return False, err or out
        return True, f"awg-quick@{iface} restarted on {srv.host}"
    except Exception as e:
        return False, str(e)


async def awg_show_raw(server_id: int | None = None) -> str:
    srv = await _resolve_server(server_id)
    if not srv:
        return ""
    return await _run(srv, f"awg show {srv.awg_interface}")
