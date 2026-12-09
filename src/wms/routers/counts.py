"""Cycle counts and count approvals, plus the inventory rules admins can change."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..db import get_db, utcnow
from ..models import ROLE_RANK, Location, Product, Role, StockCount, User, Warehouse
from ..schemas import AisleCountIn, CountCreateIn, CountSubmitIn, DecisionIn, InventorySettingsIn
from ..security import current_user, require
from ..services import counting
from .inventory import count_out

router = APIRouter(prefix="/api", tags=["counts"])


def _load(db: Session, count_id: int) -> StockCount:
    c = db.scalar(select(StockCount).where(StockCount.id == count_id).options(
        selectinload(StockCount.location), selectinload(StockCount.product), selectinload(StockCount.warehouse)))
    if not c:
        raise HTTPException(404, "Count not found.")
    return c


@router.get("/counts")
def list_counts(status: str | None = Query(default=None, max_length=80), warehouse_id: int | None = None,
                product_id: int | None = None, limit: int = Query(default=200, ge=1, le=500),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Counts, newest first. `status` takes a comma list: open, awaiting_approval, done, rejected, skipped.
    Open cycle counts hide the system number (blind counting)."""
    q = select(StockCount).options(selectinload(StockCount.location), selectinload(StockCount.product),
                                   selectinload(StockCount.warehouse), selectinload(StockCount.counted_by),
                                   selectinload(StockCount.decided_by))
    if status:
        q = q.where(StockCount.status.in_(status.split(",")))
    if warehouse_id:
        q = q.where(StockCount.warehouse_id == warehouse_id)
    if product_id:
        q = q.where(StockCount.product_id == product_id)
    order = (StockCount.due_date, StockCount.id) if status == "open" else (StockCount.id.desc(),)
    rows = list(db.scalars(q.order_by(*order).limit(limit)))
    doubt = counting.camera_disagrees(db, {(c.location_id, c.product_id) for c in rows if c.status == "open"})
    items = [{**count_out(c, blind=True), "camera_disagrees": (c.location_id, c.product_id) in doubt} for c in rows]
    summary = dict(db.execute(select(StockCount.status, func.count()).group_by(StockCount.status)).all())
    today = utcnow().date()
    done_today = db.scalar(select(func.count()).select_from(StockCount).where(
        StockCount.counted_at >= utcnow().replace(hour=0, minute=0, second=0, microsecond=0))) or 0
    overdue = db.scalar(select(func.count()).select_from(StockCount).where(
        StockCount.status == "open", StockCount.due_date < today)) or 0
    return {"items": items, "summary": {"open": summary.get("open", 0), "awaiting_approval": summary.get("awaiting_approval", 0),
                                        "done_today": done_today, "overdue": overdue},
            "accuracy": counting.accuracy(db)}


@router.post("/counts", status_code=201)
def create_count(body: CountCreateIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    """Ask for a bin to be counted (adds it to today's list)."""
    loc, product = db.get(Location, body.location_id), db.get(Product, body.product_id)
    if not loc or not product:
        raise HTTPException(404, "Bin or product not found.")
    existing = db.scalar(select(StockCount).where(StockCount.location_id == loc.id, StockCount.product_id == product.id,
                                                  StockCount.status == "open"))
    if existing:
        return count_out(_load(db, existing.id), blind=True)
    c = StockCount(warehouse_id=loc.warehouse_id, location_id=loc.id, product_id=product.id, source="manual",
                   status="open", due_date=utcnow().date(), priority_reason=f"Requested by {user.name}")
    db.add(c)
    db.flush()
    counting.auto_count(db)  # cameras count requested bins straight away when they're on
    db.commit()
    return count_out(_load(db, c.id), blind=True)


@router.post("/counts/schedule")
def schedule(user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    """Schedule today's cycle counts now (normally done automatically each day)."""
    n = counting.schedule_cycle_counts(db)
    db.commit()
    return {"scheduled": n}


@router.get("/counts/aisles")
def list_aisles(warehouse_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    """Aisles of one site, to choose which to count in full."""
    wh = db.get(Warehouse, warehouse_id)
    if not wh:
        raise HTTPException(404, "Warehouse not found.")
    return {"warehouse": wh.code, "aisles": counting.aisles(db, wh)}


@router.post("/counts/aisle")
def count_aisles(body: AisleCountIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    """Add every stocked bin in the chosen aisles to today's count list."""
    wh = db.get(Warehouse, body.warehouse_id)
    if not wh:
        raise HTTPException(404, "Warehouse not found.")
    result = counting.schedule_aisles(db, wh, body.aisles, user=user)
    db.commit()
    return result


@router.post("/counts/{count_id}/submit")
def submit(count_id: int, body: CountSubmitIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    """Blind count of a scheduled bin. Returns `recount` when the number differs the first time."""
    c = _load(db, count_id)
    outcome = counting.submit_task(db, c, body.counted, user=user, reason=body.reason, note=body.note)
    db.commit()
    return {"outcome": outcome, "count": count_out(_load(db, c.id), blind=outcome == "recount")}


@router.post("/counts/{count_id}/skip")
def skip(count_id: int, body: DecisionIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    c = _load(db, count_id)
    if c.status != "open":
        raise HTTPException(409, f"This count is already {c.status.replace('_', ' ')}.")
    c.status, c.decided_by_id, c.decided_at, c.decision_note = "skipped", user.id, utcnow(), body.note
    audit.record(db, "count.skip", "location", c.location.code, f"{user.email} skipped counting {c.product.sku} in "
                 f"{c.location.code}" + (f" ({body.note})" if body.note else ""), user=user)
    db.commit()
    return count_out(_load(db, c.id))


@router.post("/counts/{count_id}/approve")
def approve(count_id: int, body: DecisionIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    c = _load(db, count_id)
    if c.counted_by_id == user.id and ROLE_RANK[Role(user.role)] < ROLE_RANK[Role.admin]:
        raise HTTPException(403, "Someone else has to approve your own count.")
    counting.approve(db, c, user, body.note)
    db.commit()
    return count_out(_load(db, c.id))


@router.post("/counts/{count_id}/reject")
def reject(count_id: int, body: DecisionIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    c = _load(db, count_id)
    recount = counting.reject(db, c, user, body.note)
    db.commit()
    return {"count": count_out(_load(db, c.id)), "recount_id": recount.id}


@router.get("/settings/inventory")
def get_inventory_settings(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return counting.get_settings(db)


@router.patch("/settings/inventory")
def update_inventory_settings(body: InventorySettingsIn, user: User = Depends(require(Role.admin)),
                              db: Session = Depends(get_db)):
    out = counting.update_settings(db, body.model_dump(exclude_unset=True), user)
    db.commit()
    return out
