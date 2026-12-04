"""Customers: who orders ship to, their address, and their order history."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Customer, Order, OrderLine, Role, User
from ..schemas import CustomerIn, CustomerUpdateIn, iso
from ..security import current_user, require

router = APIRouter(prefix="/api", tags=["customers"])


def customer_out(c: Customer, stats: dict | None = None) -> dict:
    out = {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone, "address": c.address, "city": c.city,
           "postcode": c.postcode, "country": c.country, "x": c.x, "y": c.y, "notes": c.notes, "created_at": iso(c.created_at)}
    if stats is not None:
        out.update(stats)
    return out


def _stats(db: Session, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    rows = db.execute(select(Order.customer_id, func.count(Order.id), func.max(Order.created_at),
                             func.sum(func.coalesce(select(func.sum(OrderLine.qty)).where(OrderLine.order_id == Order.id).scalar_subquery(), 0)))
                      .where(Order.customer_id.in_(ids), Order.status != "cancelled").group_by(Order.customer_id))
    return {cid: {"orders": int(n), "last_order_at": iso(last), "units": int(units or 0)} for cid, n, last, units in rows}


@router.get("/customers")
def list_customers(q: str | None = Query(default=None, max_length=80), limit: int = Query(default=200, ge=1, le=500),
                   _: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(Customer)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Customer.name.ilike(like), Customer.email.ilike(like), Customer.city.ilike(like),
                                Customer.postcode.ilike(like)))
    customers = list(db.scalars(query.order_by(Customer.name).limit(limit)))
    stats = _stats(db, [c.id for c in customers])
    empty = {"orders": 0, "last_order_at": None, "units": 0}
    return [customer_out(c, stats.get(c.id, empty)) for c in customers]


@router.get("/customers/{customer_id}")
def get_customer(customer_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "Customer not found.")
    stats = _stats(db, [c.id]).get(c.id, {"orders": 0, "last_order_at": None, "units": 0})
    orders = [{"id": o.id, "number": o.number, "status": o.status, "created_at": iso(o.created_at),
               "shipped_at": iso(o.shipped_at), "units": sum(l.qty for l in o.lines)}
              for o in db.scalars(select(Order).where(Order.customer_id == c.id).order_by(Order.id.desc()).limit(100))]
    return {**customer_out(c, stats), "order_history": orders}


@router.post("/customers", status_code=201)
def create_customer(body: CustomerIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    if db.scalar(select(Customer).where(func.lower(Customer.name) == body.name.strip().lower())):
        raise HTTPException(409, f"A customer called {body.name} already exists.")
    c = Customer(**{**body.model_dump(), "name": body.name.strip()})
    db.add(c)
    db.flush()
    audit.record(db, "customer.create", "customer", c.id, f"Customer {c.name} added", user=user)
    db.commit()
    return customer_out(c, {"orders": 0, "last_order_at": None, "units": 0})


@router.patch("/customers/{customer_id}")
def update_customer(customer_id: int, body: CustomerUpdateIn, user: User = Depends(require(Role.operator)),
                    db: Session = Depends(get_db)):
    c = db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "Customer not found.")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(c, k, v.strip() if isinstance(v, str) else v)
    if changes:
        audit.record(db, "customer.update", "customer", c.id, f"Customer {c.name} updated: {', '.join(changes)}", user=user)
    db.commit()
    return customer_out(c)
