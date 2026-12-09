"""Purchasing, forecasting and shelf-camera endpoints."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from warehouse.forecasting import backtest

from ..db import get_db, utcnow
from ..models import Forecast, Location, POLine, Product, PurchaseOrder, Role, User, VisionObservation, Warehouse
from ..schemas import ObservationIn, POCloseShortIn, POCreateIn, POReceiveIn, iso, po_out
from ..security import current_user, require
from ..services import forecasting, purchasing, vision

router = APIRouter(prefix="/api", tags=["purchasing, forecasting, vision"])


# --- purchase orders -----------------------------------------------------------
@router.get("/purchase-orders")
def list_pos(status: str | None = None, limit: int = Query(default=100, ge=1, le=500),
             _: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(PurchaseOrder).options(selectinload(PurchaseOrder.lines).selectinload(POLine.product))
    if status:
        q = q.where(PurchaseOrder.status.in_(status.split(",")))
    codes = dict(db.execute(select(Warehouse.id, Warehouse.code)).all())
    return [{**po_out(po), "warehouse": codes.get(po.warehouse_id)}
            for po in db.scalars(q.order_by(PurchaseOrder.id.desc()).limit(limit))]


def _po_or_404(db: Session, po_id: int) -> PurchaseOrder:
    po = purchasing.load_po(db, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found.")
    return po


@router.post("/purchase-orders", status_code=201)
def create_po(body: POCreateIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    wh = db.get(Warehouse, body.warehouse_id)
    if not wh:
        raise HTTPException(404, "Warehouse not found.")
    po = purchasing.create_po(db, wh, [(l.product_id, l.qty) for l in body.lines], user=user, supplier=body.supplier)
    db.commit()
    return po_out(_po_or_404(db, po.id))


@router.post("/purchase-orders/{po_id}/approve")
def approve_po(po_id: int, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    po = _po_or_404(db, po_id)
    purchasing.approve(db, po, user)
    db.commit()
    return po_out(po)


@router.post("/purchase-orders/{po_id}/cancel")
def cancel_po(po_id: int, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    po = _po_or_404(db, po_id)
    purchasing.cancel(db, po, user)
    db.commit()
    return po_out(po)


@router.post("/purchase-orders/{po_id}/receive")
def receive_po(po_id: int, body: POReceiveIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    po = _po_or_404(db, po_id)
    location = None
    if body.location_id is not None:
        location = db.get(Location, body.location_id)
        if not location:
            raise HTTPException(404, "Bin not found.")
    lots = {k: (v.lot_code, v.expiry_date) for k, v in (body.lots or {}).items()}
    result = purchasing.receive(db, po, body.lines, user=user, damaged=body.damaged, location=location, lots=lots)
    db.commit()
    return {**po_out(po), "received_now": result["received"], "damaged_now": result["damaged"],
            "put_away": result["put_away"]}


@router.post("/purchase-orders/{po_id}/close-short")
def close_po_short(po_id: int, body: POCloseShortIn | None = None, user: User = Depends(require(Role.manager)),
                   db: Session = Depends(get_db)):
    """Stop waiting for the rest of a delivery the supplier won't send."""
    po = _po_or_404(db, po_id)
    missing = purchasing.close_short(db, po, user, body.note if body else None)
    db.commit()
    return {**po_out(po), "written_off": missing}


# --- forecasting ---------------------------------------------------------------
@router.get("/forecast/suggestions")
def reorder_suggestions(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return forecasting.suggestions(db)


@router.get("/forecast/{product_id}")
def product_forecast(product_id: int, history_days: int = Query(default=42, ge=7, le=365),
                     _: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found.")
    days, y = forecasting.history(db, p.id)
    rows = list(db.scalars(select(Forecast).where(Forecast.product_id == p.id).order_by(Forecast.day)))
    return {
        "product": {"id": p.id, "sku": p.sku, "name": p.name, "lead_time_days": p.lead_time_days},
        "history": [{"day": d.isoformat(), "qty": q} for d, q in list(zip(days, y))[-history_days:]],
        "forecast": [{"day": f.day.isoformat(), "qty": round(f.qty, 2), "sigma": round(f.sigma, 2)} for f in rows],
        "generated_at": iso(rows[0].generated_at) if rows else None,
        "backtest_7d": backtest(y, 7) if len(y) >= 28 else None,
    }


@router.post("/forecast/run")
def run_forecast(_: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    """Refresh forecasts now and let the replenishment agent draft purchase orders."""
    summary = forecasting.run_forecast(db)
    created = forecasting.replenish(db)
    db.commit()
    return {**summary, "purchase_orders_drafted": [po.number for po in created]}


# --- shelf cameras ---------------------------------------------------------------
@router.post("/vision/observations")
def post_observations(items: list[ObservationIn], user: User = Depends(require(Role.operator)),
                      db: Session = Depends(get_db)):
    """Counts from shelf cameras (or a handheld scanner). Changes stock only after two matching
    confident counts in a row."""
    if len(items) > 500:
        raise HTTPException(413, "At most 500 observations per request.")
    outcomes = []
    for it in items:
        row = db.execute(select(Location, Warehouse).join(Warehouse, Location.warehouse_id == Warehouse.id)
                         .where(Warehouse.code == it.warehouse.upper(), Location.code == it.location.upper())).first()
        product = db.scalar(select(Product).where(Product.sku == it.sku))
        if not row or not product:
            outcomes.append({"location": it.location, "sku": it.sku, "outcome": "unknown_location_or_sku"})
            continue
        outcomes.append({"location": it.location, "sku": it.sku,
                         "outcome": vision.observe(db, row[0], product, it.counted, it.confidence, it.camera)})
    db.commit()
    return {"results": outcomes}


@router.get("/vision/observations")
def list_observations(outcome: str | None = None, limit: int = Query(default=100, ge=1, le=500),
                      _: User = Depends(current_user), db: Session = Depends(get_db)):
    q = (select(VisionObservation, Location.code, Product.sku, Warehouse.code)
         .join(Location, VisionObservation.location_id == Location.id)
         .join(Warehouse, Location.warehouse_id == Warehouse.id)
         .join(Product, VisionObservation.product_id == Product.id)
         .where(VisionObservation.created_at >= utcnow() - timedelta(days=7)))
    if outcome:
        q = q.where(VisionObservation.outcome.in_(outcome.split(",")))
    return [{"id": o.id, "created_at": iso(o.created_at), "warehouse": w, "location": l, "sku": s, "camera": o.camera,
             "counted": o.counted, "system_count": o.system_count, "confidence": round(o.confidence, 2),
             "outcome": o.outcome}
            for o, l, s, w in db.execute(q.order_by(VisionObservation.id.desc()).limit(limit))]
