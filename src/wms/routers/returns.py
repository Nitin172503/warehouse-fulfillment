"""Customer returns: open one against a shipped order, check the parcel in, restock or scrap."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import Order, Product, ReturnLine, ReturnOrder, Role, User, Warehouse
from ..schemas import ReturnCreateIn, ReturnReceiveIn, iso, return_out
from ..security import current_user, require
from ..services import returns

router = APIRouter(prefix="/api", tags=["returns"])


def _with_details(q):
    return q.options(selectinload(ReturnOrder.lines).selectinload(ReturnLine.product),
                     selectinload(ReturnOrder.order), selectinload(ReturnOrder.warehouse))


def _return_or_404(db: Session, return_id: int) -> ReturnOrder:
    ret = db.scalar(_with_details(select(ReturnOrder).where(ReturnOrder.id == return_id)))
    if not ret:
        raise HTTPException(404, "Return not found.")
    return ret


@router.get("/returns")
def list_returns(status: str | None = None, q: str | None = Query(default=None, max_length=80),
                 limit: int = Query(default=100, ge=1, le=500),
                 me: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(ReturnOrder)
    if status:
        query = query.where(ReturnOrder.status.in_(status.split(",")))
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(ReturnOrder.number.ilike(like), *([] if me.is_guest else [ReturnOrder.customer.ilike(like)]),
                                ReturnOrder.order_id.in_(select(Order.id).where(Order.number.ilike(like)))))
    counts = dict(db.execute(select(ReturnOrder.status, func.count()).group_by(ReturnOrder.status)).all())
    rows = db.scalars(_with_details(query).order_by(ReturnOrder.id.desc()).limit(limit))
    return {"items": [return_out(r) for r in rows], "counts": counts, "reasons": returns.REASONS}


@router.get("/returns/returnable/{order_id}")
def returnable(order_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    """What a shipped order can still send back, line by line."""
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(404, "Order not found.")
    shipped = returns.shipped_units(db, order) if order.status == "shipped" else {}
    back = returns.already_returned(db, order)
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(shipped) or [0])))}
    home = returns.home_warehouse(db, order) if shipped else None
    return {
        "order_id": order.id, "order": order.number, "customer": order.customer, "status": order.status,
        "shipped_at": iso(order.shipped_at),
        "warehouse_id": home.id if home else None, "warehouse": home.code if home else None,
        "lines": [{"product_id": pid, "sku": products[pid].sku, "name": products[pid].name, "shipped": n,
                   "returned": back.get(pid, 0), "returnable": max(0, n - back.get(pid, 0))}
                  for pid, n in sorted(shipped.items()) if n > 0 and pid in products],
    }


@router.post("/returns", status_code=201)
def create_return(body: ReturnCreateIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    order = db.get(Order, body.order_id)
    if not order:
        raise HTTPException(404, "Order not found.")
    site = None
    if body.warehouse_id is not None:
        site = db.get(Warehouse, body.warehouse_id)
        if not site:
            raise HTTPException(404, "Warehouse not found.")
    ret = returns.create(db, order, [(l.product_id, l.qty) for l in body.lines], reason=body.reason,
                         note=body.note, user=user, warehouse=site)
    db.commit()
    return return_out(_return_or_404(db, ret.id))


@router.get("/returns/{return_id}")
def get_return(return_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    return return_out(_return_or_404(db, return_id))


@router.post("/returns/{return_id}/receive")
def receive_return(return_id: int, body: ReturnReceiveIn | None = None, user: User = Depends(require(Role.operator)),
                   db: Session = Depends(get_db)):
    ret = _return_or_404(db, return_id)
    decisions = {lid: (d.restock, d.scrap) for lid, d in body.lines.items()} if body and body.lines else None
    result = returns.receive(db, ret, decisions, user=user)
    db.commit()
    return {**return_out(_return_or_404(db, ret.id)), **result}


@router.post("/returns/{return_id}/cancel")
def cancel_return(return_id: int, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    ret = _return_or_404(db, return_id)
    returns.cancel(db, ret, user)
    db.commit()
    return return_out(ret)
