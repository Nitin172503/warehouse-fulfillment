"""Customer returns: open (customer asked) → received (parcel checked in) or cancelled.

When a return is received, each unit is either restocked, so it goes back on a shelf as a
`return` stock movement and can fill backorders, or scrapped, which is recorded but never
stocked.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..db import emit, utcnow
from ..models import Allocation, Location, Order, OrderStatus, Product, ReturnLine, ReturnOrder, User, Warehouse
from . import fulfillment, inventory

REASONS = {"damaged": "Arrived damaged", "wrong_item": "Wrong item sent", "not_needed": "No longer needed",
           "late": "Arrived too late", "other": "Other"}


class ReturnError(ValueError):
    pass


def load(db: Session, return_id: int) -> ReturnOrder | None:
    return db.scalar(select(ReturnOrder).where(ReturnOrder.id == return_id)
                     .options(selectinload(ReturnOrder.lines).selectinload(ReturnLine.product)))


def shipped_units(db: Session, order: Order) -> dict[int, int]:
    """{product_id: units that actually left the building} for a shipped order."""
    out: dict[int, int] = defaultdict(int)
    for a in db.scalars(select(Allocation).where(Allocation.order_id == order.id, Allocation.status != "cancelled")):
        out[a.product_id] += a.picked_qty
    return dict(out)


def already_returned(db: Session, order: Order, *, excluding: int | None = None) -> dict[int, int]:
    """{product_id: units on returns that are open or received} (cancelled returns don't count)."""
    q = (select(ReturnLine.product_id, ReturnLine.qty).join(ReturnOrder, ReturnLine.return_id == ReturnOrder.id)
         .where(ReturnOrder.order_id == order.id, ReturnOrder.status != "cancelled"))
    if excluding:
        q = q.where(ReturnOrder.id != excluding)
    out: dict[int, int] = defaultdict(int)
    for pid, qty in db.execute(q):
        out[pid] += qty
    return dict(out)


def returnable(db: Session, order: Order) -> dict[int, int]:
    """{product_id: units the customer can still send back}."""
    if order.status != OrderStatus.shipped.value:
        return {}
    back = already_returned(db, order)
    return {pid: n - back.get(pid, 0) for pid, n in shipped_units(db, order).items() if n - back.get(pid, 0) > 0}


def home_warehouse(db: Session, order: Order) -> Warehouse | None:
    """The site most of the order shipped from: returns go back there unless someone picks another."""
    per_site: dict[int, int] = defaultdict(int)
    for a in db.scalars(select(Allocation).where(Allocation.order_id == order.id, Allocation.status != "cancelled")):
        per_site[a.warehouse_id] += a.picked_qty
    if not per_site:
        return None
    return db.get(Warehouse, max(per_site, key=lambda w: (per_site[w], -w)))


def create(db: Session, order: Order, lines: list[tuple[int, int]], *, reason: str, note: str | None,
           user: User | None, warehouse: Warehouse | None = None) -> ReturnOrder:
    if order.status != OrderStatus.shipped.value:
        raise ReturnError(f"{order.number} hasn't shipped, so there's nothing to return (it is {order.status})")
    if reason not in REASONS:
        raise ReturnError(f"unknown reason '{reason}'")
    wanted: dict[int, int] = defaultdict(int)
    for pid, qty in lines:
        if qty <= 0:
            raise ReturnError("quantities must be at least 1")
        wanted[pid] += qty
    if not wanted:
        raise ReturnError("choose at least one item to return")
    left = returnable(db, order)
    names = dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_(list(wanted)))).all())
    for pid, qty in wanted.items():
        if qty > left.get(pid, 0):
            sku = names.get(pid, f"product {pid}")
            raise ReturnError(f"{sku}: only {left.get(pid, 0)} units of {order.number} can still be returned")
    site = warehouse or home_warehouse(db, order)
    if site is None:
        raise ReturnError(f"can't tell which site {order.number} shipped from; choose one")
    ret = ReturnOrder(order_id=order.id, warehouse_id=site.id, customer=order.customer, reason=reason,
                      note=(note or "").strip() or None, created_by_id=user.id if user else None,
                      lines=[ReturnLine(product_id=p, qty=q) for p, q in wanted.items()])
    db.add(ret)
    db.flush()
    ret.number = f"RT-{ret.id:05d}"
    audit.record(db, "return.create", "return", ret.number,
                 f"{ret.number} opened for {order.number} ({order.customer}): {sum(wanted.values())} units, "
                 f"{REASONS[reason].lower()}; coming back to {site.code}", user=user)
    emit(db, "return", id=ret.id)
    return ret


def receive(db: Session, ret: ReturnOrder, decisions: dict[int, tuple[int, int]] | None, *, user: User | None) -> dict:
    """Check the parcel in. `decisions` maps return line id → (restock, scrap); together they must
    cover the whole line. Default: restock everything."""
    if ret.status != "open":
        raise ReturnError(f"{ret.number} is {ret.status}; only open returns can be received")
    known = {l.id for l in ret.lines}
    if decisions and (unknown := [i for i in decisions if i not in known]):
        raise ReturnError(f"line(s) {unknown} aren't on {ret.number}")
    plan: list[tuple[ReturnLine, int, int]] = []
    for line in ret.lines:
        restock, scrap = (decisions or {}).get(line.id, (line.qty, 0))
        if restock < 0 or scrap < 0:
            raise ReturnError("quantities can't be negative")
        if restock + scrap != line.qty:
            raise ReturnError(f"{line.product.sku}: {line.qty} units came back; restock and scrap must add up to that")
        plan.append((line, restock, scrap))
    warehouse = db.get(Warehouse, ret.warehouse_id)
    who = audit.actor_of(user)
    put_away: list[dict] = []
    for line, restock, scrap in plan:
        if restock:
            for stock, n in inventory.receive(db, warehouse, line.product, restock, actor=who, user=user,
                                              reference=ret.number, kind="return", note=REASONS[ret.reason]):
                put_away.append({"sku": line.product.sku, "name": line.product.name,
                                 "location": (stock.location or db.get(Location, stock.location_id)).code, "qty": n})
        line.restocked_qty, line.scrapped_qty = restock, scrap
    ret.status, ret.received_at = "received", utcnow()
    restocked, scrapped = sum(p[1] for p in plan), sum(p[2] for p in plan)
    audit.record(db, "return.receive", "return", ret.number,
                 f"{ret.number} received at {warehouse.code}: {restocked} restocked, {scrapped} scrapped",
                 user=user, level="warning" if scrapped else "info")
    emit(db, "return", id=ret.id)
    db.flush()
    if restocked:
        fulfillment.retry_backorders(db)
    return {"restocked": restocked, "scrapped": scrapped, "put_away": put_away}


def cancel(db: Session, ret: ReturnOrder, user: User) -> None:
    if ret.status != "open":
        raise ReturnError(f"{ret.number} is {ret.status} and can't be cancelled")
    ret.status = "cancelled"
    audit.record(db, "return.cancel", "return", ret.number, f"{ret.number} cancelled", user=user)
    emit(db, "return", id=ret.id)
