"""Управление пользователями: список, карточка, действия."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from admin_web.services.tg_notify import send_user_message
from bot.config import TARIFFS
from bot.database import repo
from bot.database.models import Payment, Subscription, User, VpnKey
from bot.services.amnezia import get_service
from bot.services.key_manager import (
    disable_user_keys,
    enable_user_keys,
    issue_key_for_user,
    make_qr_png,
)

router = APIRouter(prefix="/users")


def _fmt_dt_human(dt: datetime) -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%d.%m.%Y %H:%M")


def _aware(dt):
    """SQLite возвращает naive datetime — добавляем UTC, иначе арифметика падает."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _kind_from_user(user: User, active_sub: Subscription | None) -> str:
    now = datetime.now(tz=timezone.utc)
    if user.is_banned:
        return "Забанен"
    if active_sub:
        days_left = max(0, (_aware(active_sub.expires_at) - now).days)
        return f"Активна ({active_sub.tariff_code}, осталось {days_left}д)"
    if user.trial_used:
        return "Триал использован"
    return "Новый"


@router.get("", response_class=HTMLResponse)
async def list_users(
    request: Request,
    db: AsyncSession = Depends(get_db),
    q: str = Query("", description="поиск по id/username/first_name"),
    filter: str = Query("all", description="all|active|banned|trial"),
    page: int = Query(1, ge=1),
):
    PER_PAGE = 50
    now = datetime.now(tz=timezone.utc)

    base = select(User)
    if q:
        users = await repo.search_users(db, q, limit=200)
    else:
        if filter == "active":
            users = await repo.active_sub_users(db, limit=PER_PAGE * 10)
        elif filter == "banned":
            users = list(
                (
                    await db.execute(select(User).where(User.is_banned.is_(True)).order_by(desc(User.created_at)))
                )
                .scalars()
                .all()
            )
        elif filter == "trial":
            users = list(
                (
                    await db.execute(
                        select(User)
                        .where(User.trial_used.is_(True))
                        .order_by(desc(User.created_at))
                    )
                )
                .scalars()
                .all()
            )
        else:
            users = list(
                (
                    await db.execute(select(User).order_by(desc(User.created_at)).limit(500))
                )
                .scalars()
                .all()
            )

    # пагинация
    total = len(users)
    start = (page - 1) * PER_PAGE
    page_users = users[start : start + PER_PAGE]

    # подтягиваем активную подписку массово
    ids = [u.id for u in page_users]
    active_map: dict[int, Subscription] = {}
    if ids:
        subs_q = (
            select(Subscription)
            .where(
                Subscription.user_id.in_(ids),
                Subscription.is_active.is_(True),
                Subscription.expires_at > now,
            )
        )
        for s in (await db.execute(subs_q)).scalars():
            active_map[s.user_id] = s

    rows = []
    for u in page_users:
        sub = active_map.get(u.id)
        rows.append(
            {
                "u": u,
                "sub": sub,
                "status": _kind_from_user(u, sub),
                "days_left": (_aware(sub.expires_at) - now).days if sub else None,
            }
        )

    return templates.TemplateResponse(
        "users_list.html",
        ctx(
            request,
            rows=rows,
            total=total,
            page=page,
            per_page=PER_PAGE,
            q=q,
            filter=filter,
            has_next=(start + PER_PAGE) < total,
            has_prev=page > 1,
        ),
    )


@router.get("/{user_id}", response_class=HTMLResponse)
async def user_card(request: Request, user_id: int, db: AsyncSession = Depends(get_db)):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404, "user not found")

    sub = await repo.get_active_subscription(db, user.id)
    keys = await repo.get_user_keys(db, user.id)
    paid = await repo.get_user_paid_sum(db, user.id)

    # история подписок
    subs_q = (
        select(Subscription).where(Subscription.user_id == user.id).order_by(desc(Subscription.starts_at))
    )
    sub_history = list((await db.execute(subs_q)).scalars().all())

    # история платежей
    pay_q = select(Payment).where(Payment.user_id == user.id).order_by(desc(Payment.created_at))
    payments = list((await db.execute(pay_q)).scalars().all())

    now = datetime.now(tz=timezone.utc)
    days_left = (_aware(sub.expires_at) - now).days if sub else None

    # серверы для формы выпуска ключа и для отображения в таблице ключей
    all_servers = await repo.list_servers(db)
    active_servers = [s for s in all_servers if s.is_active]
    servers_map = {s.id: s for s in all_servers}

    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "users_card.html",
        ctx(
            request,
            u=user,
            sub=sub,
            keys=keys,
            paid=paid,
            sub_history=sub_history,
            payments=payments,
            days_left=days_left,
            tariffs=TARIFFS,
            active_servers=active_servers,
            servers_map=servers_map,
            flash=flash,
        ),
    )


# ---------- actions ----------


@router.post("/{user_id}/grant")
async def grant_sub(
    user_id: int,
    days: int = Form(..., ge=1, le=3650),
    tariff_code: str = Form("manual"),
    db: AsyncSession = Depends(get_db),
):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    sub = await repo.admin_extend(db, user, days=days, tariff_code=tariff_code)
    await send_user_message(
        user.tg_id,
        f"✅ Админ продлил твою подписку на <b>{days} дней</b>.\n"
        f"Активна до <b>{_fmt_dt_human(sub.expires_at)}</b>.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/revoke")
async def revoke_sub(user_id: int, db: AsyncSession = Depends(get_db)):
    """Снять активную подписку (деактивировать)."""
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    sub = await repo.get_active_subscription(db, user.id)
    had_sub = sub is not None
    if sub:
        sub.is_active = False
        sub.expires_at = datetime.now(tz=timezone.utc)
        await db.commit()
    try:
        await disable_user_keys(db, user)
    except Exception:
        pass
    if had_sub:
        await send_user_message(
            user.tg_id,
            "⛔ Админ отозвал твою подписку. Ключи отключены.\n"
            "Если это ошибка — напиши в поддержку.",
        )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/bonus")
async def bonus_days(
    user_id: int,
    days: int = Form(..., ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    sub = await repo.admin_extend(db, user, days=days, tariff_code="bonus")
    await send_user_message(
        user.tg_id,
        f"🎁 Админ начислил тебе <b>+{days} бонусных дней</b>.\n"
        f"Подписка активна до <b>{_fmt_dt_human(sub.expires_at)}</b>.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/ban")
async def ban(user_id: int, db: AsyncSession = Depends(get_db)):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    await repo.set_user_banned(db, user.id, True)
    try:
        await disable_user_keys(db, user)
    except Exception:
        pass
    await send_user_message(
        user.tg_id,
        "⛔ Твой аккаунт заблокирован администратором. Все ключи отключены.\n"
        "Если это ошибка — напиши в поддержку.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/unban")
async def unban(user_id: int, db: AsyncSession = Depends(get_db)):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    await repo.set_user_banned(db, user.id, False)
    await send_user_message(
        user.tg_id,
        "✅ Блокировка снята администратором. Можешь снова пользоваться ботом.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/freeze")
async def freeze(user_id: int, db: AsyncSession = Depends(get_db)):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    try:
        await disable_user_keys(db, user)
    except Exception:
        pass
    await send_user_message(
        user.tg_id,
        "⏸ Админ временно отключил твои VPN-ключи. Подписка не отменена — "
        "когда ключи включат обратно, всё снова заработает.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/unfreeze")
async def unfreeze(user_id: int, db: AsyncSession = Depends(get_db)):
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)
    try:
        await enable_user_keys(db, user)
    except Exception:
        pass
    await send_user_message(
        user.tg_id,
        "▶️ Твои VPN-ключи снова включены. Подключайся как обычно.",
    )
    return RedirectResponse(f"/users/{user_id}", status_code=303)


# ---------- keys ----------


@router.post("/{user_id}/issue_key")
async def issue_key(
    user_id: int,
    request: Request,
    server_id: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Выпускает новый ключ для пользователя на выбранном сервере (или авто-балансировка)."""
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)

    sid: int | None = None
    if server_id.strip():
        try:
            sid = int(server_id)
        except ValueError:
            sid = None

    try:
        key, _conf = await issue_key_for_user(db, user, server_id=sid)
    except Exception as exc:
        request.session["flash"] = f"❌ Не удалось выпустить ключ: {exc}"
        return RedirectResponse(f"/users/{user_id}", status_code=303)

    # уведомим юзера
    if key.server_id:
        srv = await repo.get_server(db, key.server_id)
        loc = srv.name if srv else "VPN-сервер"
    else:
        loc = "VPN-сервер"
    await send_user_message(
        user.tg_id,
        f"🔑 Админ выпустил тебе новый ключ на <b>{loc}</b>.\n"
        f"Открой бота → «Мой VPN», чтобы скачать <code>.conf</code>/QR.",
    )
    request.session["flash"] = f"✅ Ключ {key.name} выпущен на сервере id={key.server_id}"
    return RedirectResponse(f"/users/{user_id}", status_code=303)


@router.post("/{user_id}/keys/{key_id}/delete")
async def delete_key(
    user_id: int,
    key_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Удаляет ключ полностью — peer с сервера и запись из БД."""
    user = await repo.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(404)

    keys = await repo.get_user_keys(db, user.id)
    key = next((k for k in keys if k.id == key_id), None)
    if not key:
        request.session["flash"] = "❌ Ключ не найден"
        return RedirectResponse(f"/users/{user_id}", status_code=303)

    # удаляем peer на сервере (если получится)
    if key.server_id:
        srv = await repo.get_server(db, key.server_id)
        if srv:
            try:
                svc = get_service(srv)
                await svc.remove_peer(key.name)
            except Exception as exc:
                request.session["flash"] = (
                    f"⚠️ Peer на сервере не удалён ({exc}), но из БД ключ удалю"
                )

    # удаляем из БД
    await db.delete(key)
    await db.commit()

    if "flash" not in request.session:
        request.session["flash"] = f"🗑 Ключ {key.name} удалён"
    return RedirectResponse(f"/users/{user_id}", status_code=303)
