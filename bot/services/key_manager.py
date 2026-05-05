"""
Логика «выдать пользователю ключ» — связывает БД и AmneziaWG (мульти-сервер).
Здесь же: активация/деактивация всех ключей пользователя при смене статуса подписки.
"""
from __future__ import annotations

import io
import logging

import qrcode
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database import repo
from bot.database.models import Server, User, VpnKey
from bot.services.amnezia import (
    generate_keypair,
    generate_preshared_key,
    get_service,
    next_address,
)

logger = logging.getLogger(__name__)


async def _resolve_server(session: AsyncSession, server_id: int | None) -> Server:
    """Возвращает Server: указанный, либо авто-балансированный, либо default."""
    if server_id is not None:
        srv = await repo.get_server(session, server_id)
        if not srv or not srv.is_active:
            raise RuntimeError(f"Сервер id={server_id} не найден или отключён")
        return srv

    # Авто-балансировка
    srv = await repo.pick_server_for_new_key(session)
    if srv:
        return srv

    # Fallback на default (если все заполнены)
    srv = await repo.get_default_server(session)
    if not srv:
        raise RuntimeError("Нет ни одного активного VPN-сервера. Добавь в админке.")
    return srv


async def issue_key_for_user(
    session: AsyncSession,
    user: User,
    *,
    name: str | None = None,
    server_id: int | None = None,
) -> tuple[VpnKey, str]:
    """Создаёт ключ в БД, добавляет пир на выбранный сервер, возвращает (key, client_conf_text)."""
    srv = await _resolve_server(session, server_id)
    svc = get_service(srv)

    # адрес — внутри подсети ЭТОГО сервера
    used = await repo.get_used_addresses_for_server(session, srv.id)
    address = next_address(used, subnet=srv.awg_subnet)

    private_key, public_key = generate_keypair()
    psk = generate_preshared_key()
    name = name or f"tg{user.tg_id}_{public_key[:8]}"

    # добавляем на сервер
    await svc.add_peer(name=name, public_key=public_key, preshared_key=psk, address=address)

    # сохраняем
    key = await repo.add_key(
        session,
        user_id=user.id,
        server_id=srv.id,
        name=name,
        public_key=public_key,
        private_key=private_key,
        preshared_key=psk,
        address=address,
        is_active=True,
    )

    # клиентский конфиг — параметры обфускации сервера
    server_pub = await svc.get_server_public_key()
    obf = await svc.get_obfuscation_params()
    conf_text = svc.build_client_conf(
        private_key=private_key,
        preshared_key=psk,
        address=address,
        server_public_key=server_pub,
        obf=obf,
    )
    return key, conf_text


async def rebuild_conf_text(session: AsyncSession, key: VpnKey) -> str:
    """Воссоздаёт клиентский .conf для существующего ключа (использует сервер ключа)."""
    srv = None
    if key.server_id:
        srv = await repo.get_server(session, key.server_id)
    if srv is None:
        srv = await repo.get_default_server(session)
    if srv is None:
        raise RuntimeError("Нет VPN-серверов для генерации конфига")

    svc = get_service(srv)
    server_pub = await svc.get_server_public_key()
    obf = await svc.get_obfuscation_params()
    return svc.build_client_conf(
        private_key=key.private_key,
        preshared_key=key.preshared_key or "",
        address=key.address,
        server_public_key=server_pub,
        obf=obf,
    )


async def disable_user_keys(session: AsyncSession, user: User) -> None:
    """Удаляет пиры со всех серверов, где у юзера есть ключи. is_active=False в БД."""
    keys = await repo.get_user_keys(session, user.id)
    # группируем по server_id чтобы не дёргать SSH повторно
    by_server: dict[int | None, list[VpnKey]] = {}
    for k in keys:
        by_server.setdefault(k.server_id, []).append(k)

    for sid, group in by_server.items():
        if sid is None:
            logger.warning("ключи без server_id — пропускаю удаление пиров")
            continue
        srv = await repo.get_server(session, sid)
        if not srv:
            logger.warning("сервер id=%s не найден, пропускаю", sid)
            continue
        svc = get_service(srv)
        for k in group:
            try:
                await svc.remove_peer(k.name)
            except Exception as e:
                logger.warning("Не смог удалить peer %s на %s: %s", k.name, srv.host, e)

    await repo.set_keys_active(session, user.id, False)


async def enable_user_keys(session: AsyncSession, user: User) -> None:
    """Возвращает пиры на серверы, где они были (например, после продления подписки)."""
    keys = await repo.get_user_keys(session, user.id)
    by_server: dict[int | None, list[VpnKey]] = {}
    for k in keys:
        by_server.setdefault(k.server_id, []).append(k)

    for sid, group in by_server.items():
        if sid is None:
            continue
        srv = await repo.get_server(session, sid)
        if not srv:
            continue
        svc = get_service(srv)
        for k in group:
            try:
                await svc.add_peer(
                    name=k.name,
                    public_key=k.public_key,
                    preshared_key=k.preshared_key or "",
                    address=k.address,
                )
            except Exception as e:
                logger.warning("Не смог вернуть peer %s на %s: %s", k.name, srv.host, e)

    await repo.set_keys_active(session, user.id, True)


def make_qr_png(conf_text: str) -> bytes:
    qr = qrcode.QRCode(border=1, box_size=6)
    qr.add_data(conf_text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
