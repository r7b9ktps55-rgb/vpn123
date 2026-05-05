"""Сырой просмотр таблиц БД."""
from __future__ import annotations

import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import desc, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from admin_web.deps import ctx, get_db, templates
from bot.database.db import engine
from bot.database.models import Base, Payment, Subscription, User, VpnKey

router = APIRouter(prefix="/db")

TABLES = {
    "users": User,
    "subscriptions": Subscription,
    "payments": Payment,
    "vpn_keys": VpnKey,
}


async def _columns(model) -> list[str]:
    return [c.name for c in model.__table__.columns]


def _row_as_dict(obj, cols: list[str]) -> dict:
    out = {}
    for c in cols:
        v = getattr(obj, c, None)
        if isinstance(v, datetime):
            v = v.isoformat(sep=" ", timespec="seconds")
        out[c] = v
    return out


@router.get("", response_class=HTMLResponse)
async def index(request: Request, db: AsyncSession = Depends(get_db)):
    # сводка по каждой таблице
    from sqlalchemy import func

    summary = []
    for name, model in TABLES.items():
        n = (await db.execute(select(func.count()).select_from(model))).scalar_one()
        summary.append({"name": name, "count": n})
    return templates.TemplateResponse("database.html", ctx(request, summary=summary, table=None))


@router.get("/{table}", response_class=HTMLResponse)
async def table_view(
    request: Request,
    table: str,
    db: AsyncSession = Depends(get_db),
    q: str = Query(""),
    page: int = Query(1, ge=1),
):
    if table not in TABLES:
        return templates.TemplateResponse("database.html", ctx(request, summary=[], table=None))
    PER_PAGE = 100
    model = TABLES[table]
    cols = await _columns(model)

    stmt = select(model)
    if q:
        str_cols = [c for c in model.__table__.columns if "CHAR" in str(c.type).upper() or "TEXT" in str(c.type).upper()]
        if str_cols:
            stmt = stmt.where(or_(*[col.ilike(f"%{q}%") for col in str_cols]))
        elif q.isdigit():
            # если чисто число — ищем по id
            if "id" in cols:
                stmt = stmt.where(model.id == int(q))

    # сортировка по id desc
    if hasattr(model, "id"):
        stmt = stmt.order_by(desc(model.id))

    all_rows = (await db.execute(stmt)).scalars().all()
    total = len(all_rows)
    start = (page - 1) * PER_PAGE
    page_rows = all_rows[start : start + PER_PAGE]

    return templates.TemplateResponse(
        "database_table.html",
        ctx(
            request,
            table=table,
            cols=cols,
            rows=[_row_as_dict(r, cols) for r in page_rows],
            total=total,
            page=page,
            per_page=PER_PAGE,
            q=q,
            has_next=(start + PER_PAGE) < total,
            has_prev=page > 1,
        ),
    )


@router.get("/{table}/export.csv")
async def export_csv(table: str, db: AsyncSession = Depends(get_db)):
    if table not in TABLES:
        return HTMLResponse("unknown table", status_code=404)
    model = TABLES[table]
    cols = await _columns(model)

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    all_rows = (await db.execute(select(model))).scalars().all()
    for r in all_rows:
        writer.writerow(_row_as_dict(r, cols))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{table}.csv"'},
    )
