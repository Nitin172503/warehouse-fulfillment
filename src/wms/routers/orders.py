from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import Allocation, AuditEntry, Location, Order, OrderLine, PickJob, Product, Role, User, Warehouse
from ..schemas import OrderCreateIn, PickIn, audit_out, iso, order_summary
from ..security import current_user, require
from ..services import fulfillment, picking

router = APIRouter(prefix="/api", tags=["orders"])


def _names(db: Session) -> dict[int, str]:
    return dict(db.execute(select(Product.id, Product.name)).all())


@router.get("/orders")
def list_orders(
    status: str | None = None,
    q: str | None = Query(default=None, max_length=80),
    warehouse_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    me: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Order)
    if status:
        query = query.where(Order.status.in_(status.split(",")))
    if q:
        like = f"%{q.strip()}%"
        sku_match = select(OrderLine.order_id).join(Product, OrderLine.product_id == Product.id).where(
            or_(Product.sku.ilike(like), Product.name.ilike(like)))
        query = query.where(or_(Order.number.ilike(like), Order.id.in_(sku_match),
                                *([] if me.is_guest else [Order.customer.ilike(like)])))
    if warehouse_id:
        query = query.where(Order.id.in_(select(Allocation.order_id).where(Allocation.warehouse_id == warehouse_id,
                                                                           Allocation.status != "cancelled")))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(Order.id.desc()).limit(limit).offset(offset)
                      .options(selectinload(Order.lines), selectinload(Order.allocations)))
    names = _names(db)
    counts = dict(db.execute(select(Order.status, func.count()).group_by(Order.status)).all())
    return {"items": [order_summary(o, names) for o in rows], "total": total, "counts": counts}


@router.post("/orders", status_code=201)
def create_order(body: OrderCreateIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    if body.customer_id is None and not body.customer:
        raise HTTPException(422, "Choose a customer or type a customer name.")
    order = fulfillment.create_order(db, customer=body.customer, customer_id=body.customer_id,
                                     dest=(body.destination.x, body.destination.y) if body.destination else None,
                                     lines=[(l.product_id, l.qty) for l in body.lines], user=user)
    db.commit()
    return order_summary(order, _names(db))


@router.get("/orders/{order_id}")
def get_order(order_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.scalar(select(Order).where(Order.id == order_id).options(
        selectinload(Order.lines).selectinload(OrderLine.product),
        selectinload(Order.allocations).selectinload(Allocation.location),
        selectinload(Order.allocations).selectinload(Allocation.product),
        selectinload(Order.jobs)))
    if not order:
        raise HTTPException(404, "Order not found.")
    codes = dict(db.execute(select(Warehouse.id, Warehouse.code)).all())
    remaining = fulfillment.unallocated(order)
    history = db.scalars(select(AuditEntry).where(AuditEntry.entity == "order", AuditEntry.entity_id == order.number)
                         .order_by(AuditEntry.id))
    return {
        **order_summary(order, _names(db)),
        "lines": [{"product_id": l.product_id, "sku": l.product.sku, "name": l.product.name, "qty": l.qty,
                   "unallocated": remaining.get(l.product_id, 0)} for l in order.lines],
        "allocations": [{"id": a.id, "warehouse_id": a.warehouse_id, "warehouse": codes.get(a.warehouse_id),
                         "location": a.location.code, "product_id": a.product_id, "sku": a.product.sku,
                         "name": a.product.name, "qty": a.qty, "picked_qty": a.picked_qty, "status": a.status,
                         "job_id": a.pick_job_id} for a in order.allocations],
        "jobs": [{"id": j.id, "warehouse": codes.get(j.warehouse_id), "status": j.status, "robot_id": j.robot_id,
                  "started_at": iso(j.started_at), "finished_at": iso(j.finished_at)} for j in order.jobs],
        "history": [audit_out(a) for a in history],
    }


def _order_or_404(db: Session, order_id: int) -> Order:
    order = fulfillment.load_order(db, order_id, lock=True)
    if not order:
        raise HTTPException(404, "Order not found.")
    return order


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: int, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    order = _order_or_404(db, order_id)
    fulfillment.cancel_order(db, order, user)
    db.commit()
    return {"ok": True, "status": order.status}


@router.post("/orders/{order_id}/ship")
def ship_order(order_id: int, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    order = _order_or_404(db, order_id)
    fulfillment.ship_order(db, order, user=user)
    db.commit()
    return {"ok": True, "status": order.status}


@router.post("/orders/ship-ready")
def ship_ready(user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    """Ship every order that's fully picked and waiting at the dock (oldest first)."""
    orders = list(db.scalars(select(Order).where(Order.status == "picked").order_by(Order.picked_at, Order.id).limit(500)))
    for o in orders:
        fulfillment.ship_order(db, o, user=user)
    db.commit()
    return {"shipped": len(orders), "numbers": [o.number for o in orders]}


@router.get("/allocations")
def list_allocations(location_id: int | None = None, status: str = "reserved", _: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    """Picks waiting at a bin (for hand-held picking / scanner mode)."""
    q = (select(Allocation, Order.number, Order.customer, Product.sku, Product.name, Location.code)
         .join(Order, Allocation.order_id == Order.id).join(Product, Allocation.product_id == Product.id)
         .join(Location, Allocation.location_id == Location.id).where(Allocation.status == status))
    if location_id:
        q = q.where(Allocation.location_id == location_id)
    return [{"id": a.id, "order_id": a.order_id, "order": num, "customer": cust, "sku": sku, "name": name,
             "location": loc, "qty": a.qty, "picked_qty": a.picked_qty, "status": a.status}
            for a, num, cust, sku, name, loc in db.execute(q.order_by(Allocation.id).limit(100))]


@router.post("/allocations/{allocation_id}/pick")
def confirm_pick(allocation_id: int, body: PickIn, user: User = Depends(require(Role.operator)),
                 db: Session = Depends(get_db)):
    """Confirm a pick by hand (or from an external robot fleet manager)."""
    alloc = db.get(Allocation, allocation_id)
    if not alloc:
        raise HTTPException(404, "Allocation not found.")
    job = db.get(PickJob, alloc.pick_job_id)
    if job.robot_id is not None and job.status == "in_progress":
        raise HTTPException(409, "A robot is already picking this job.")
    order = picking.confirm_pick(db, alloc, body.picked, user)
    db.commit()
    return {"ok": True, "status": order.status}
