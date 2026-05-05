"""Управление промокодами в админке."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.config import TARIFFS
from bot.database import repo
from bot.database.models import PromoCode, PromoKind, PromoRedemption, User

router = APIRouter(prefix="/promos")


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    # ожидаем формат datetime-local: 'YYYY-MM-DDTHH:MM'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _format_dt_for_input(dt: datetime | None) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")


@router.get("", response_class=HTMLResponse)
async def list_view(request: Request, db: AsyncSession = Depends(get_db)):
    promos = await repo.list_promos(db)
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "promos_list.html",
        ctx(
            request,
            promos=promos,
            tariffs=list(TARIFFS.values()),
            kinds=[k.value for k in PromoKind],
            flash=flash,
        ),
    )


@router.post("/create")
async def create(
    request: Request,
    code: str = Form(...),
    kind: str = Form(...),
    value: int = Form(..., ge=1),
    description: str = Form(""),
    max_uses: str = Form(""),
    max_uses_per_user: int = Form(1, ge=1, le=100),
    expires_at: str = Form(""),
    applies_to: str = Form(""),  # CSV кодов тарифов
    db: AsyncSession = Depends(get_db),
):
    code_clean = (code or "").strip().upper()
    if not code_clean or len(code_clean) > 32:
        request.session["flash"] = "❌ Невалидный код (1–32 символа)"
        return RedirectResponse("/promos", status_code=303)

    if kind not in [k.value for k in PromoKind]:
        request.session["flash"] = "❌ Невалидный тип скидки"
        return RedirectResponse("/promos", status_code=303)

    if kind == PromoKind.PERCENT.value and not (1 <= value <= 99):
        request.session["flash"] = "❌ Процент скидки должен быть от 1 до 99"
        return RedirectResponse("/promos", status_code=303)

    # уникальность кода
    existing = (
        await db.execute(select(PromoCode).where(PromoCode.code == code_clean))
    ).scalar_one_or_none()
    if existing:
        request.session["flash"] = f"❌ Код {code_clean} уже существует"
        return RedirectResponse("/promos", status_code=303)

    # applies_to: только валидные коды тарифов
    valid_codes = set(TARIFFS.keys())
    applies_clean = ",".join(
        c.strip() for c in applies_to.split(",") if c.strip() in valid_codes
    ) or None

    max_uses_int: int | None = None
    if max_uses.strip():
        try:
            max_uses_int = int(max_uses)
            if max_uses_int < 1:
                max_uses_int = None
        except ValueError:
            max_uses_int = None

    await repo.create_promo(
        db,
        code=code_clean,
        kind=kind,
        value=value,
        description=(description or "").strip() or None,
        max_uses=max_uses_int,
        max_uses_per_user=max_uses_per_user,
        expires_at=_parse_dt(expires_at),
        applies_to=applies_clean,
        is_active=True,
    )
    request.session["flash"] = f"✅ Промокод {code_clean} создан"
    return RedirectResponse("/promos", status_code=303)


@router.get("/{promo_id}", response_class=HTMLResponse)
async def detail(promo_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    promo = await repo.get_promo_by_id(db, promo_id)
    if not promo:
        raise HTTPException(404, "promo not found")

    redemptions = await repo.list_redemptions_for_promo(db, promo_id, limit=200)
    # подтянем юзеров для отображения
    user_ids = list({r.user_id for r in redemptions})
    users_map = {}
    if user_ids:
        users = (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()
        users_map = {u.id: u for u in users}

    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "promos_detail.html",
        ctx(
            request,
            promo=promo,
            redemptions=redemptions,
            users_map=users_map,
            tariffs=list(TARIFFS.values()),
            kinds=[k.value for k in PromoKind],
            expires_input=_format_dt_for_input(promo.expires_at),
            flash=flash,
        ),
    )


@router.post("/{promo_id}/save")
async def save(
    promo_id: int,
    request: Request,
    description: str = Form(""),
    value: int = Form(..., ge=1),
    max_uses: str = Form(""),
    max_uses_per_user: int = Form(1, ge=1, le=100),
    expires_at: str = Form(""),
    applies_to: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    promo = await repo.get_promo_by_id(db, promo_id)
    if not promo:
        raise HTTPException(404)

    promo.description = (description or "").strip() or None
    promo.value = value
    promo.max_uses_per_user = max_uses_per_user
    if max_uses.strip():
        try:
            n = int(max_uses)
            promo.max_uses = n if n >= 1 else None
        except ValueError:
            pass
    else:
        promo.max_uses = None
    promo.expires_at = _parse_dt(expires_at)
    valid_codes = set(TARIFFS.keys())
    promo.applies_to = ",".join(
        c.strip() for c in applies_to.split(",") if c.strip() in valid_codes
    ) or None

    await db.commit()
    request.session["flash"] = "✅ Сохранено"
    return RedirectResponse(f"/promos/{promo_id}", status_code=303)


@router.post("/{promo_id}/toggle")
async def toggle(promo_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    promo = await repo.get_promo_by_id(db, promo_id)
    if not promo:
        raise HTTPException(404)
    promo.is_active = not promo.is_active
    await db.commit()
    state = "включён" if promo.is_active else "выключен"
    request.session["flash"] = f"Промокод {state}"
    return RedirectResponse(f"/promos/{promo_id}", status_code=303)


@router.post("/{promo_id}/delete")
async def delete(promo_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    promo = await repo.get_promo_by_id(db, promo_id)
    if not promo:
        raise HTTPException(404)
    code = promo.code
    await db.delete(promo)
    await db.commit()
    request.session["flash"] = f"🗑 Промокод {code} удалён"
    return RedirectResponse("/promos", status_code=303)
