"""Lots and expiry dates: what's on the shelf by lot, what's expiring, and writing off expired stock."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Location, Product, Role, StockLot, User, Warehouse
from ..security import current_user, require
from ..services import counting, lots

router = APIRouter(prefix="/api", tags=["lots"])


class WriteOffIn(BaseModel):
    lot_ids: list[int] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=255)


@router.get("/lots")
def list_lots(status: str = Query(default="all", pattern="^(all|expired|soon|ok|attention)$"),
              warehouse_id: int | None = None, product_id: int | None = None,
              q: str | None = Query(default=None, max_length=80), _: User = Depends(current_user),
              db: Session = Depends(get_db)):
    """Lots on the shelf, soonest expiry first. `attention` = expired or expiring within the warning window."""
    warn = int(counting.get_settings(db)["expiry_warning_days"])
    query = (select(StockLot, Location.code, Warehouse.id, Warehouse.code, Product)
             .join(Location, StockLot.location_id == Location.id)
             .join(Warehouse, Location.warehouse_id == Warehouse.id)
             .join(Product, StockLot.product_id == Product.id)
             .where(StockLot.qty > 0)
             .order_by(StockLot.expiry_date.is_(None), StockLot.expiry_date, Product.sku, Location.code))
    if warehouse_id:
        query = query.where(Warehouse.id == warehouse_id)
    if product_id:
        query = query.where(StockLot.product_id == product_id)
    if q:
        like = f"%{q}%"
        query = query.where(or_(Product.sku.ilike(like), Product.name.ilike(like), StockLot.lot_code.ilike(like),
                                Location.code.ilike(like)))
    items, totals = [], {k: {"lots": 0, "units": 0, "value": 0.0} for k in ("expired", "soon", "ok", "no_date")}
    for lot, loc, wid, wcode, p in db.execute(query):
        st, left = lots.status_of(lot.expiry_date, warn)
        t = totals[st]
        t["lots"] += 1
        t["units"] += lot.qty
        t["value"] += lot.qty * p.unit_cost
        if status == "all" or st == status or (status == "attention" and st in ("expired", "soon")):
            items.append({"id": lot.id, "lot_code": lot.lot_code, "expiry_date": lot.expiry_date.isoformat() if lot.expiry_date else None,
                          "days_left": left, "status": st, "qty": lot.qty, "value": round(lot.qty * p.unit_cost, 2),
                          "product_id": p.id, "sku": p.sku, "name": p.name, "warehouse_id": wid, "warehouse": wcode,
                          "location": loc, "received_at": lot.received_at.isoformat() + "Z"})
    tracked = [p for (p,) in db.execute(select(Product.id).where(Product.track_expiry.is_(True)))]
    if product_id:
        tracked = [p for p in tracked if p == product_id]
    return {"items": items[:1000], "warning_days": warn,
            "summary": {k: {**v, "value": round(v["value"], 2)} for k, v in totals.items()},
            "tracked_products": len(tracked), "units_without_lot": sum(lots.untracked_units(db, tracked).values())}


@router.post("/lots/write-off")
def write_off(body: WriteOffIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    result = lots.write_off(db, body.lot_ids, user=user, note=body.note)
    db.commit()
    return result
