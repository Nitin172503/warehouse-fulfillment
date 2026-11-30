"""Demand forecasting and the replenishment agent.

Uses the ridge-regression forecaster from the simulation package (trend, day-of-week, lags),
trained on daily units ordered per product. The replenishment agent then drafts purchase
orders where a site's stock position falls below its reorder point; a manager approves them.
"""

from __future__ import annotations

import math
from statistics import NormalDist
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from warehouse.forecasting import RidgeForecaster, backtest

from .. import audit
from ..db import emit, utcnow
from ..models import Allocation, DemandHistory, Forecast, Order, OrderLine, POLine, Product, PurchaseOrder, Warehouse
from . import inventory, purchasing

AGENT = "agent:replenishment"
FORECAST_AGENT = "agent:forecasting"
Z_SERVICE = 1.65      # ~95% cycle service level
COVER_DAYS = 7
SHARE_WINDOW_DAYS = 14


def refresh_demand_history(db: Session, days: int = 30) -> None:
    """Roll recorded orders (excluding cancelled) up into daily demand, up to yesterday."""
    today = utcnow().date()
    start = today - timedelta(days=days)
    day_col = func.date(Order.created_at)
    rows = db.execute(
        select(OrderLine.product_id, day_col, func.sum(OrderLine.qty))
        .join(Order, OrderLine.order_id == Order.id)
        .where(Order.created_at >= start, Order.created_at < today, Order.status != "cancelled")
        .group_by(OrderLine.product_id, day_col)
    ).all()
    recorded = {(pid, d if isinstance(d, date) else date.fromisoformat(str(d))): int(q) for pid, d, q in rows}
    existing = {(h.product_id, h.day): h for h in db.scalars(select(DemandHistory).where(DemandHistory.day >= start))}
    first_order_day = db.scalar(select(func.min(func.date(Order.created_at))))
    if first_order_day is None:
        return
    first_order_day = first_order_day if isinstance(first_order_day, date) else date.fromisoformat(str(first_order_day))
    for pid in db.scalars(select(Product.id)):
        d = max(start, first_order_day)
        while d < today:
            qty = recorded.get((pid, d), 0)
            row = existing.get((pid, d))
            if row:
                row.qty = qty
            else:
                db.add(DemandHistory(product_id=pid, day=d, qty=qty))
            d += timedelta(days=1)


def history(db: Session, product_id: int) -> tuple[list[date], list[float]]:
    rows = db.execute(select(DemandHistory.day, DemandHistory.qty).where(DemandHistory.product_id == product_id)
                      .order_by(DemandHistory.day)).all()
    if not rows:
        return [], []
    by_day = {d: q for d, q in rows}
    days, d = [], rows[0][0]
    while d <= rows[-1][0]:
        days.append(d)
        d += timedelta(days=1)
    return days, [float(by_day.get(d, 0)) for d in days]


def run_forecast(db: Session, horizon: int = 28) -> dict:
    refresh_demand_history(db)
    model = RidgeForecaster()
    tomorrow = utcnow().date() + timedelta(days=1)
    products = list(db.scalars(select(Product).where(Product.is_active.is_(True))))
    db.execute(delete(Forecast))
    errors = []
    for p in products:
        _, y = history(db, p.id)
        fit = model.fit(y)
        pred = model.predict(fit, y, horizon) if y else np.zeros(horizon)
        for i, q in enumerate(pred):
            db.add(Forecast(product_id=p.id, day=tomorrow + timedelta(days=i), qty=float(q), sigma=float(fit.sigma)))
        if len(y) >= 28:
            errors.append(backtest(y, 7))
    summary = {
        "products": len(products),
        "wape_model": round(float(np.mean([e["wape_model"] for e in errors])), 3) if errors else None,
        "wape_naive": round(float(np.mean([e["wape_seasonal_naive"] for e in errors])), 3) if errors else None,
    }
    audit.record(db, "forecast.run", "forecast", None,
                 f"Forecast refreshed for {len(products)} products"
                 + (f" (7-day error {summary['wape_model']:.0%} vs {summary['wape_naive']:.0%} naive)" if errors else ""),
                 actor=FORECAST_AGENT, **summary)
    emit(db, "forecast")
    return summary


def forecast_for(db: Session, product_id: int, days: int) -> tuple[float, float]:
    """(total expected units over the next `days`, daily sigma)."""
    rows = db.execute(select(Forecast.qty, Forecast.sigma).where(Forecast.product_id == product_id)
                      .order_by(Forecast.day).limit(days)).all()
    if not rows:
        return 0.0, 0.0
    return float(sum(r[0] for r in rows)), float(rows[0][1])


PRIOR_DAYS = 7  # weight of the even-split prior, in days of forecast demand


def warehouse_shares(db: Session) -> dict[tuple[int, int], float]:
    """Each online site's share of demand per product: recent allocations, smoothed toward an
    even split by a prior worth PRIOR_DAYS of forecast demand. Without the prior, the first few
    orders after go-live (or after an outage) would make one site look like it takes 100%."""
    since = utcnow() - timedelta(days=SHARE_WINDOW_DAYS)
    rows = db.execute(
        select(Allocation.warehouse_id, Allocation.product_id, func.sum(Allocation.qty))
        .join(Order, Allocation.order_id == Order.id).where(Order.created_at >= since, Allocation.status != "cancelled")
        .group_by(Allocation.warehouse_id, Allocation.product_id)
    ).all()
    online = list(db.scalars(select(Warehouse.id).where(Warehouse.is_online.is_(True))))
    totals: dict[int, float] = defaultdict(float)
    per: dict[tuple[int, int], float] = defaultdict(float)
    for wid, pid, q in rows:
        if wid in online:
            per[(wid, pid)] += float(q)
            totals[pid] += float(q)
    pids = list(db.scalars(select(Product.id)))
    n = max(1, len(online))
    out = {}
    for p in pids:
        prior = forecast_for(db, p, PRIOR_DAYS)[0]
        denom = totals[p] + prior
        for w in online:
            out[(w, p)] = (per[(w, p)] + prior / n) / denom if denom else 1 / n
    return out


def open_po_qty(db: Session) -> dict[tuple[int, int], int]:
    rows = db.execute(
        select(PurchaseOrder.warehouse_id, POLine.product_id, func.sum(POLine.qty - POLine.received_qty))
        .join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.status.in_(("draft", "ordered")))
        .group_by(PurchaseOrder.warehouse_id, POLine.product_id)
    ).all()
    return {(w, p): int(q or 0) for w, p, q in rows}


def z_for(service_level: float | None) -> float:
    """Safety factor for a target chance of not running out during the lead time."""
    sl = min(0.999, max(0.5, service_level or 0.95))
    return NormalDist().inv_cdf(sl)


def suggestions(db: Session) -> list[dict]:
    """Where each online site stands against its reorder point, per product."""
    shares, on_order = warehouse_shares(db), open_po_qty(db)
    avail = inventory.available_by_warehouse(db)
    out = []
    for wh in db.scalars(select(Warehouse).where(Warehouse.is_online.is_(True)).order_by(Warehouse.code)):
        for p in db.scalars(select(Product).where(Product.is_active.is_(True)).order_by(Product.sku)):
            share = shares.get((wh.id, p.id), 0.0)
            lead_demand, sigma = forecast_for(db, p.id, p.lead_time_days)
            cover_demand, _ = forecast_for(db, p.id, COVER_DAYS)
            rop = share * (lead_demand + z_for(p.service_level) * sigma * math.sqrt(p.lead_time_days))
            position = avail.get(wh.id, {}).get(p.id, 0) + on_order.get((wh.id, p.id), 0)
            qty = math.ceil(rop + share * cover_demand - position) if position < rop else 0
            out.append({"warehouse_id": wh.id, "warehouse": wh.code, "product_id": p.id, "sku": p.sku, "name": p.name,
                        "share": round(share, 3), "reorder_point": round(rop, 1), "position": position,
                        "suggested_qty": max(0, qty)})
    return out


def replenish(db: Session) -> list[PurchaseOrder]:
    """Draft one purchase order per site covering every product below its reorder point."""
    by_wh: dict[int, list[dict]] = defaultdict(list)
    for s in suggestions(db):
        if s["suggested_qty"] > 0:
            by_wh[s["warehouse_id"]].append(s)
    created = []
    for wid, items in by_wh.items():
        wh = db.get(Warehouse, wid)
        reason = "Below reorder point: " + "; ".join(
            f"{s['sku']} position {s['position']} < {s['reorder_point']}" for s in items)
        created.append(purchasing.create_po(db, wh, [(s["product_id"], s["suggested_qty"]) for s in items],
                                            user=None, source="agent", reason=reason, actor=AGENT))
    return created
