from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db, utcnow
from ..models import Location, PickJob, Product, Robot, Role, Stock, StockMovement, User, Warehouse
from ..schemas import WarehouseCreateIn, iso
from ..security import current_user, require
from ..services import fulfillment, seed

router = APIRouter(prefix="/api", tags=["warehouses & robots"])


def _summary(db: Session, w: Warehouse) -> dict:
    robots = list(db.scalars(select(Robot).where(Robot.warehouse_id == w.id).order_by(Robot.code)))
    queued = db.scalar(select(func.count()).select_from(PickJob).where(PickJob.warehouse_id == w.id,
                                                                     PickJob.status == "queued"))
    units = db.scalar(select(func.coalesce(func.sum(Stock.on_hand), 0)).join(Location, Stock.location_id == Location.id)
                      .where(Location.warehouse_id == w.id))
    return {"id": w.id, "code": w.code, "name": w.name, "x": w.x, "y": w.y, "online": w.is_online,
            "aisles": w.aisles, "aisle_length": w.aisle_length, "queued_jobs": queued, "units_on_hand": int(units),
            "robots": [{"id": r.id, "code": r.code, "status": r.status, "battery": round(r.battery),
                        "jobs_completed": r.jobs_completed, "distance": r.distance} for r in robots]}


@router.get("/warehouses")
def list_warehouses(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return [_summary(db, w) for w in db.scalars(select(Warehouse).order_by(Warehouse.code))]


@router.post("/warehouses", status_code=201)
def create_warehouse(body: WarehouseCreateIn, user: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    if db.scalar(select(Warehouse).where(func.upper(Warehouse.code) == body.code.upper())):
        raise HTTPException(409, f"Warehouse {body.code.upper()} already exists.")
    w = seed.create_warehouse(db, body.code, body.name, body.x, body.y, aisles=body.aisles,
                              aisle_length=body.aisle_length, robots=body.robots)
    audit.record(db, "warehouse.create", "warehouse", w.code,
                 f"Warehouse {w.code} added with {len(w.locations)} bins and {body.robots} robots", user=user)
    db.commit()
    return _summary(db, w)


@router.get("/warehouses/{warehouse_id}/floor")
def floor(warehouse_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    """Everything the live floor map draws: bins with stock, robots with their remaining route."""
    w = db.get(Warehouse, warehouse_id)
    if not w:
        raise HTTPException(404, "Warehouse not found.")
    stock = {}
    for s, sku, name in db.execute(select(Stock, Product.sku, Product.name).join(Product, Stock.product_id == Product.id)
                                   .join(Location, Stock.location_id == Location.id).where(Location.warehouse_id == w.id)):
        if s.on_hand or s.reserved or s.location_id not in stock:
            stock[s.location_id] = {"sku": sku, "name": name, "on_hand": s.on_hand, "reserved": s.reserved}
    week_ago = utcnow() - timedelta(days=7)
    picks = dict(db.execute(select(StockMovement.location_id, func.sum(-StockMovement.delta))
                            .where(StockMovement.warehouse_id == w.id, StockMovement.kind == "pick",
                                   StockMovement.created_at >= week_ago)
                            .group_by(StockMovement.location_id)).all())
    robots = []
    for r in db.scalars(select(Robot).where(Robot.warehouse_id == w.id).order_by(Robot.code)):
        job = db.scalar(select(PickJob).where(PickJob.robot_id == r.id, PickJob.status == "in_progress"))
        route, stops, order = [], [], None
        if job and job.route:
            route = job.route["path"][job.progress:]
            stops = [job.route["path"][int(i) - 1] for i in job.route["stops"] if int(i) > job.progress and int(i) > 0]
            order = job.order.number
        robots.append({"id": r.id, "code": r.code, "status": r.status, "x": r.x, "y": r.y, "battery": round(r.battery),
                       "order": order, "route": route, "stops": stops})
    return {
        "id": w.id, "code": w.code, "online": w.is_online, "width": 3 * w.aisles + 1, "height": w.aisle_length + 2,
        "dock": [0, 0],
        "bins": [{"id": l.id, "code": l.code, "x": l.x, "y": l.y, "capacity": l.capacity,
                  "picks_7d": int(picks.get(l.id) or 0), "last_counted_at": iso(l.last_counted_at),
                  **stock.get(l.id, {"sku": None, "on_hand": 0, "reserved": 0})}
                 for l in db.scalars(select(Location).where(Location.warehouse_id == w.id))],
        "robots": robots,
    }


@router.post("/warehouses/{warehouse_id}/offline")
def take_offline(warehouse_id: int, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    w = db.get(Warehouse, warehouse_id)
    if not w:
        raise HTTPException(404, "Warehouse not found.")
    moved = fulfillment.set_online(db, w, False, user=user, reason="manual")
    db.commit()
    return {"ok": True, "moved_jobs": moved}


@router.post("/warehouses/{warehouse_id}/online")
def bring_online(warehouse_id: int, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    w = db.get(Warehouse, warehouse_id)
    if not w:
        raise HTTPException(404, "Warehouse not found.")
    fulfillment.set_online(db, w, True, user=user, reason="manual")
    db.commit()
    return {"ok": True}
