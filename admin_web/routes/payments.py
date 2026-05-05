"""Страница платежей с фильтрами."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.database.models import Payment, User

router = APIRouter(prefix="/payments")


@router.get("", response_class=HTMLResponse)
async def list_payments(
    request: Request,
    db: AsyncSession = Depends(get_db),
    status: str = Query(""),
    method: str = Query(""),
    days: int = Query(30, ge=1, le=365),
    page: int = Query(1, ge=1),
):
    PER_PAGE = 50
    since = datetime.now(tz=timezone.utc) - timedelta(days=days)
    q = select(Payment, User).join(User, Payment.user_id == User.id).where(Payment.created_at >= since)
    if status:
        q = q.where(Payment.status == status)
    if method:
        q = q.where(Payment.method == method)
    q = q.order_by(desc(Payment.created_at))

    all_rows = list((await db.execute(q)).all())
    total = len(all_rows)
    start = (page - 1) * PER_PAGE
    page_rows = all_rows[start : start + PER_PAGE]

    # сводки
    sum_q = (
        select(Payment.currency, func.count(), func.sum(Payment.amount))
        .where(Payment.created_at >= since, Payment.status == "paid")
        .group_by(Payment.currency)
    )
    if method:
        sum_q = sum_q.where(Payment.method == method)
    sums = list((await db.execute(sum_q)).all())

    return templates.TemplateResponse(
        "payments.html",
        ctx(
            request,
            rows=page_rows,
            total=total,
            sums=sums,
            page=page,
            per_page=PER_PAGE,
            status=status,
            method=method,
            days=days,
            has_next=(start + PER_PAGE) < total,
            has_prev=page > 1,
        ),
    )
