"""Просмотр и редактирование тарифов. Хранится в таблице tariff_overrides."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import Column, Integer, String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from admin_web.deps import ctx, get_db, templates
from bot.config import TARIFFS
from bot.database.models import Base

router = APIRouter(prefix="/tariffs")


class TariffOverride(Base):
    __tablename__ = "tariff_overrides"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    label: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price_rub: Mapped[int] = mapped_column(Integer)
    price_stars: Mapped[int] = mapped_column(Integer)
    price_usd_cents: Mapped[int] = mapped_column(Integer, default=0)


@router.get("", response_class=HTMLResponse)
async def view(request: Request, db: AsyncSession = Depends(get_db)):
    overrides = {
        o.code: o for o in (await db.execute(select(TariffOverride))).scalars().all()
    }

    rows = []
    for code, t in TARIFFS.items():
        o = overrides.get(code)
        rows.append(
            {
                "code": code,
                "label": o.label if o else t.label,
                "days": o.days if o else t.days,
                "price_rub": o.price_rub if o else t.price_rub,
                "price_stars": o.price_stars if o else t.price_stars,
                "price_usd": (o.price_usd_cents / 100) if o else t.price_usd,
                "overridden": o is not None,
            }
        )

    flash = request.session.pop("flash", None)
    return templates.TemplateResponse("tariffs.html", ctx(request, rows=rows, flash=flash))


@router.post("/{code}/save")
async def save(
    request: Request,
    code: str,
    label: str = Form(...),
    days: int = Form(..., ge=1, le=3650),
    price_rub: int = Form(..., ge=0),
    price_stars: int = Form(..., ge=0),
    price_usd: float = Form(..., ge=0),
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(select(TariffOverride).where(TariffOverride.code == code))
    ).scalar_one_or_none()
    if existing:
        existing.label = label
        existing.days = days
        existing.price_rub = price_rub
        existing.price_stars = price_stars
        existing.price_usd_cents = int(price_usd * 100)
    else:
        db.add(
            TariffOverride(
                code=code,
                label=label,
                days=days,
                price_rub=price_rub,
                price_stars=price_stars,
                price_usd_cents=int(price_usd * 100),
            )
        )
    await db.commit()

    # применяем in-memory, чтобы не ждать рестарта
    if code in TARIFFS:
        TARIFFS[code].label = label
        TARIFFS[code].days = days
        TARIFFS[code].price_rub = price_rub
        TARIFFS[code].price_stars = price_stars
        TARIFFS[code].price_usd = price_usd

    request.session["flash"] = f"Тариф {code} сохранён"
    return RedirectResponse("/tariffs", status_code=303)


@router.post("/{code}/reset")
async def reset(request: Request, code: str, db: AsyncSession = Depends(get_db)):
    existing = (
        await db.execute(select(TariffOverride).where(TariffOverride.code == code))
    ).scalar_one_or_none()
    if existing:
        await db.delete(existing)
        await db.commit()
    request.session["flash"] = f"Тариф {code} сброшен к дефолту (до рестарта бота)"
    return RedirectResponse("/tariffs", status_code=303)
