"""The fulfillment agent: decides which warehouse(s) ship each order, and re-decides when
things change (a site goes offline, a bin turns out short, stock arrives for a backorder).

Every decision is written to the audit log with a plain-language reason.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..db import emit, utcnow
from ..models import Allocation, Customer, Order, OrderLine, OrderStatus, PickJob, Product, User, Warehouse
from . import inventory

AGENT = "agent:fulfillment"
SHIP_COST_PER_KM = 0.05
BACKLOG_PENALTY = 0.5
SPLIT_PENALTY = 2.0
OPEN_JOB = ("queued", "in_progress")


class OrderError(ValueError):
    pass


# --- pure planning ---------------------------------------------------------
@dataclass
class Candidate:
    warehouse_id: int
    cost: float
    available: dict[int, int]


def plan(need: dict[int, int], candidates: list[Candidate]) -> tuple[dict[int, dict[int, int]], dict[int, int]]:
    """Cheapest single site that can ship everything; otherwise a greedy split maximising units
    covered per unit of cost. Returns ({warehouse_id: {product_id: qty}}, leftover)."""
    full = [c for c in candidates if all(c.available.get(p, 0) >= q for p, q in need.items())]
    if full:
        best = min(full, key=lambda c: c.cost)
        return {best.warehouse_id: dict(need)}, {}
    remaining, result, pool = dict(need), {}, list(candidates)
    while remaining and pool:
        def coverage(c: Candidate) -> int:
            return sum(min(q, c.available.get(p, 0)) for p, q in remaining.items())

        scored = [(coverage(c) / (c.cost + SPLIT_PENALTY), c) for c in pool if coverage(c) > 0]
        if not scored:
            break
        best = max(scored, key=lambda x: x[0])[1]
        take = {p: min(q, best.available.get(p, 0)) for p, q in remaining.items()}
        take = {p: q for p, q in take.items() if q > 0}
        result[best.warehouse_id] = take
        for p, q in take.items():
            remaining[p] -= q
            if not remaining[p]:
                del remaining[p]
        pool.remove(best)
    return result, remaining


# --- order state -------------------------------------------------------------
def demand(order: Order) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for line in order.lines:
        out[line.product_id] += line.qty
    return dict(out)


def unallocated(order: Order) -> dict[int, int]:
    covered: dict[int, int] = defaultdict(int)
    for a in order.allocations:
        covered[a.product_id] += a.covers
    return {p: q - covered[p] for p, q in demand(order).items() if q - covered[p] > 0}


def refresh_status(db: Session, order: Order) -> str:
    if order.status in (OrderStatus.cancelled.value, OrderStatus.shipped.value):
        return order.status
    before = order.status
    if unallocated(order):
        order.status = OrderStatus.backordered.value
    elif any(j.status == "in_progress" for j in order.jobs):
        order.status = OrderStatus.picking.value
    elif any(j.status == "queued" for j in order.jobs):
        order.status = OrderStatus.allocated.value
    else:
        order.status = OrderStatus.picked.value
        order.picked_at = order.picked_at or utcnow()
    if order.status != before:
        emit(db, "order", id=order.id, status=order.status)
    return order.status


def load_order(db: Session, order_id: int, *, lock: bool = False) -> Order | None:
    q = select(Order).where(Order.id == order_id).options(
        selectinload(Order.lines), selectinload(Order.allocations), selectinload(Order.jobs))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.scalar(q)


def backlog_by_warehouse(db: Session) -> dict[int, int]:
    rows = db.execute(select(PickJob.warehouse_id, func.count()).where(PickJob.status.in_(OPEN_JOB))
                      .group_by(PickJob.warehouse_id))
    return {wid: n for wid, n in rows}


# --- acting --------------------------------------------------------------------
def route_order(db: Session, order: Order, *, reason: str = "new order", exclude: frozenset[int] = frozenset()) -> dict:
    need = unallocated(order)
    if not need or order.status in (OrderStatus.cancelled.value, OrderStatus.shipped.value):
        return {}
    online = list(db.scalars(select(Warehouse).where(Warehouse.is_online.is_(True))))
    avail = inventory.available_by_warehouse(db, list(need))
    backlog = backlog_by_warehouse(db)
    candidates = [
        Candidate(w.id, math.dist((w.x, w.y), (order.dest_x, order.dest_y)) * SHIP_COST_PER_KM
                  + backlog.get(w.id, 0) * BACKLOG_PENALTY, avail.get(w.id, {}))
        for w in online if w.id not in exclude
    ]
    result, leftover = plan(need, candidates)
    codes = {w.id: w.code for w in online}
    skus = dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_(list(need)))).all())

    for wid, lines in result.items():
        job = PickJob(order=order, warehouse_id=wid, status="queued")
        db.add(job)
        for pid, qty in lines.items():
            for stock, take in inventory.reserve(db, wid, pid, qty):
                db.add(Allocation(order=order, job=job, warehouse_id=wid, location_id=stock.location_id,
                                  product_id=pid, qty=take))
        emit(db, "job", warehouse_id=wid)

    was_backordered = order.status == OrderStatus.backordered.value
    db.flush()
    refresh_status(db, order)

    plan_text = " + ".join(f"{codes[w]} ({', '.join(f'{q}× {skus[p]}' for p, q in l.items())})" for w, l in result.items())
    left_text = ", ".join(f"{q}× {skus[p]}" for p, q in leftover.items())
    if result or (leftover and not was_backordered):
        rerouted = reason != "new order" and bool(result)
        if rerouted:
            order.reroute_count += 1
        summary = f"{order.number}: " + (f"ship from {plan_text}" if result else "no stock anywhere")
        if leftover:
            summary += f"; backordered {left_text}"
        audit.record(db, "reroute" if rerouted else "route", "order", order.number, summary, actor=AGENT,
                     level="warning" if leftover or rerouted else "info", reason=reason,
                     plan={codes[w]: {skus[p]: q for p, q in l.items()} for w, l in result.items()},
                     backordered={skus[p]: q for p, q in leftover.items()})
    return result


def find_or_create_customer(db: Session, name: str, dest: tuple[float, float]) -> Customer:
    """Orders always belong to a customer record: reuse one with the same name, else create it."""
    name = name.strip() or "Walk-in customer"
    c = db.scalar(select(Customer).where(func.lower(Customer.name) == name.lower()).order_by(Customer.id).limit(1))
    if c is None:
        c = Customer(name=name, x=float(dest[0]), y=float(dest[1]))
        db.add(c)
        db.flush()
    return c


def create_order(db: Session, *, customer: str | None = None, dest: tuple[float, float] | None = None,
                 lines: list[tuple[int, int]], user: User | None, source: str = "manual",
                 customer_id: int | None = None) -> Order:
    if not lines:
        raise OrderError("an order needs at least one line")
    merged: dict[int, int] = defaultdict(int)
    for pid, qty in lines:
        if qty <= 0:
            raise OrderError("quantities must be at least 1")
        merged[pid] += qty
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(merged))))}
    missing = [pid for pid in merged if pid not in products or not products[pid].is_active]
    if missing:
        raise OrderError(f"unknown or inactive product id(s): {missing}")
    if customer_id is not None:
        cust = db.get(Customer, customer_id)
        if cust is None:
            raise OrderError("unknown customer")
    elif customer:
        cust = find_or_create_customer(db, customer, dest or (50.0, 50.0))
    else:
        raise OrderError("an order needs a customer")
    dest = dest or (cust.x, cust.y)
    order = Order(customer=cust.name, customer_id=cust.id, dest_x=float(dest[0]), dest_y=float(dest[1]),
                  source=source, created_by_id=user.id if user else None,
                  lines=[OrderLine(product_id=p, qty=q) for p, q in merged.items()])
    db.add(order)
    db.flush()
    order.number = f"ORD-{order.id:06d}"
    audit.record(db, "order.create", "order", order.number,
                 f"{order.number} placed for {order.customer} ({sum(merged.values())} units)",
                 user=user, actor=None if user else f"{source}")
    route_order(db, order)
    emit(db, "order", id=order.id, status=order.status)
    return order


def _cancel_job(db: Session, job: PickJob) -> None:
    for a in job.allocations:
        if a.status == "reserved":
            inventory.release(db, a.location_id, a.product_id, a.qty)
            a.status = "cancelled"
    job.status = "cancelled"
    job.finished_at = utcnow()
    emit(db, "job", warehouse_id=job.warehouse_id)


def cancel_order(db: Session, order: Order, user: User) -> None:
    if order.status in (OrderStatus.shipped.value, OrderStatus.cancelled.value):
        raise OrderError(f"order is already {order.status}")
    if any(j.status == "in_progress" for j in order.jobs) or any(a.status in ("picked", "short") for a in order.allocations):
        raise OrderError("picking has started; this order can't be cancelled any more")
    for job in order.jobs:
        if job.status == "queued":
            _cancel_job(db, job)
    order.status = OrderStatus.cancelled.value
    audit.record(db, "order.cancel", "order", order.number, f"{order.number} cancelled", user=user)
    emit(db, "order", id=order.id, status=order.status)


def ship_order(db: Session, order: Order, *, user: User | None, actor: str | None = None) -> None:
    if order.status != OrderStatus.picked.value:
        raise OrderError("only fully picked orders can be shipped")
    order.status = OrderStatus.shipped.value
    order.shipped_at = utcnow()
    audit.record(db, "order.ship", "order", order.number, f"{order.number} shipped", user=user, actor=actor)
    emit(db, "order", id=order.id, status=order.status)


def set_online(db: Session, warehouse: Warehouse, online: bool, *, user: User | None, reason: str = "") -> int:
    """Take a site offline (queued work moves elsewhere) or bring it back. Returns jobs moved."""
    if warehouse.is_online == online:
        return 0
    warehouse.is_online = online
    emit(db, "warehouse", id=warehouse.id)
    if online:
        audit.record(db, "warehouse.online", "warehouse", warehouse.code, f"{warehouse.code} is back online",
                     user=user, reason=reason)
        db.flush()
        retry_backorders(db)
        return 0
    jobs = list(db.scalars(select(PickJob).where(PickJob.warehouse_id == warehouse.id, PickJob.status == "queued")
                           .options(selectinload(PickJob.allocations))))
    for job in jobs:
        _cancel_job(db, job)
    audit.record(db, "warehouse.offline", "warehouse", warehouse.code,
                 f"{warehouse.code} taken offline; {len(jobs)} queued pick jobs moved to other sites",
                 user=user, level="critical", reason=reason)
    db.flush()
    for order_id in sorted({j.order_id for j in jobs}):
        order = load_order(db, order_id)
        if order:
            route_order(db, order, reason=f"{warehouse.code} went offline", exclude=frozenset({warehouse.id}))
            refresh_status(db, order)
    return len(jobs)


def retry_backorders(db: Session, limit: int = 100) -> int:
    """Try to fill backordered orders, oldest first. Returns how many got new allocations."""
    ids = list(db.scalars(select(Order.id).where(Order.status == OrderStatus.backordered.value)
                          .order_by(Order.created_at).limit(limit)))
    filled = 0
    for oid in ids:
        order = load_order(db, oid)
        if order and route_order(db, order, reason="backorder retry: stock became available"):
            filled += 1
    return filled
