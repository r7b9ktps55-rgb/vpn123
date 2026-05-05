"""Дашборд — главная страница."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.database import repo
from bot.database.models import Payment, PaymentStatus, User
from bot.services.server_stats import collect_stats

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, db: AsyncSession = Depends(get_db)):
    counts = await repo.count_users_by_filter(db)
    revenue = await repo.total_revenue(db)
    by_method = await repo.payments_by_method(db)

    # регистрации за 14 дней
    since = datetime.now(tz=timezone.utc) - timedelta(days=14)
    q = (
        select(func.date(User.created_at), func.count())
        .where(User.created_at >= since)
        .group_by(func.date(User.created_at))
        .order_by(func.date(User.created_at))
    )
    rows = (await db.execute(q)).all()
    reg_labels = [str(r[0]) for r in rows]
    reg_data = [int(r[1]) for r in rows]

    # выручка по дням (RUB) за 30 дней
    since30 = datetime.now(tz=timezone.utc) - timedelta(days=30)
    q = (
        select(func.date(Payment.paid_at), func.sum(Payment.amount))
        .where(
            Payment.status == PaymentStatus.PAID.value,
            Payment.currency == "RUB",
            Payment.paid_at.is_not(None),
            Payment.paid_at >= since30,
        )
        .group_by(func.date(Payment.paid_at))
        .order_by(func.date(Payment.paid_at))
    )
    rows = (await db.execute(q)).all()
    rev_labels = [str(r[0]) for r in rows]
    rev_data = [int(r[1] or 0) / 100 for r in rows]  # копейки → рубли

    try:
        server = await collect_stats()
    except Exception:
        server = None

    return templates.TemplateResponse(
        "dashboard.html",
        ctx(
            request,
            counts=counts,
            revenue=revenue,
            by_method=by_method,
            reg_labels=reg_labels,
            reg_data=reg_data,
            rev_labels=rev_labels,
            rev_data=rev_data,
            server=server,
        ),
    )
