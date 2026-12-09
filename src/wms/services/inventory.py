"""Stock operations. Every change updates `Stock` and appends a `StockMovement` in one transaction."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..db import emit
from ..models import Location, Product, Stock, StockMovement, User, Warehouse


class StockError(ValueError):
    pass


def stock_row(db: Session, location_id: int, product_id: int, *, lock: bool = False, create: bool = True) -> Stock | None:
    q = select(Stock).where(Stock.location_id == location_id, Stock.product_id == product_id)
    if lock:  # re-read the row: a cached copy could be stale and silently undo someone else's change
        q = q.with_for_update().execution_options(populate_existing=True)
    row = db.scalar(q)
    if row is None and create:
        row = Stock(location_id=location_id, product_id=product_id, on_hand=0, reserved=0)
        db.add(row)
        db.flush()
    return row


def _available_expr():
    return case((Stock.on_hand > Stock.reserved, Stock.on_hand - Stock.reserved), else_=0)


def available_by_warehouse(db: Session, product_ids: list[int] | None = None, *, online_only: bool = True) -> dict[int, dict[int, int]]:
    """{warehouse_id: {product_id: units available to promise}}"""
    q = (
        select(Location.warehouse_id, Stock.product_id, func.sum(_available_expr()))
        .join(Location, Stock.location_id == Location.id)
        .join(Warehouse, Location.warehouse_id == Warehouse.id)
        .group_by(Location.warehouse_id, Stock.product_id)
    )
    if online_only:
        q = q.where(Warehouse.is_online.is_(True))
    if product_ids is not None:
        q = q.where(Stock.product_id.in_(product_ids))
    out: dict[int, dict[int, int]] = defaultdict(dict)
    for wid, pid, avail in db.execute(q):
        out[wid][pid] = int(avail or 0)
    return out


def record_movement(db: Session, stock: Stock, delta: int, kind: str, *, actor: str, user: User | None = None,
                    reference: str | None = None, note: str | None = None, reason: str | None = None) -> None:
    if not delta:
        return
    loc = stock.location or db.get(Location, stock.location_id)
    db.add(StockMovement(warehouse_id=loc.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                         delta=delta, kind=kind, reason=reason, reference=reference, note=note, actor=actor,
                         user_id=user.id if user else None))
    emit(db, "stock", warehouse_id=loc.warehouse_id, product_id=stock.product_id)


def bin_load(db: Session, location_ids: list[int]) -> dict[int, int]:
    """Units currently on the shelf per bin (all products)."""
    if not location_ids:
        return {}
    rows = db.execute(select(Stock.location_id, func.sum(Stock.on_hand)).where(Stock.location_id.in_(location_ids))
                      .group_by(Stock.location_id))
    return {lid: int(q or 0) for lid, q in rows}


def room(loc: Location, load: int) -> float:
    return float("inf") if loc.capacity is None else max(0, loc.capacity - load)


def put_away_plan(db: Session, warehouse: Warehouse, product: Product, qty: int) -> list[tuple[Location, int]]:
    """Where inbound stock goes: bins already holding the product (fullest first, to keep stock
    together) up to their capacity, then empty bins. Raises if the site can't hold it all."""
    locs = list(db.scalars(select(Location).where(Location.warehouse_id == warehouse.id).order_by(Location.code)))
    load = bin_load(db, [l.id for l in locs])
    holding = {sid: oh for sid, oh in db.execute(
        select(Stock.location_id, Stock.on_hand).join(Location, Stock.location_id == Location.id)
        .where(Location.warehouse_id == warehouse.id, Stock.product_id == product.id))}
    mixed = {lid for (lid,) in db.execute(select(Stock.location_id).join(Location, Stock.location_id == Location.id)
                                          .where(Location.warehouse_id == warehouse.id, Stock.product_id != product.id,
                                                 Stock.on_hand > 0))}
    same = sorted((l for l in locs if l.id in holding and l.id not in mixed), key=lambda l: -holding[l.id])
    empty = [l for l in locs if not load.get(l.id) and l.id not in holding]
    plan, left = [], qty
    for loc in same + empty:
        take = int(min(left, room(loc, load.get(loc.id, 0))))
        if take > 0:
            plan.append((loc, take))
            left -= take
        if not left:
            return plan
    raise StockError(f"{warehouse.code} has no room for {left} more × {product.sku}: add bins or raise bin capacity")


def put_away_location(db: Session, warehouse: Warehouse, product: Product) -> Location:
    return put_away_plan(db, warehouse, product, 1)[0][0]


def receive(db: Session, warehouse: Warehouse, product: Product, qty: int, *, actor: str, user: User | None = None,
            reference: str | None = None, location: Location | None = None, kind: str = "receipt",
            note: str | None = None) -> list[tuple[Stock, int]]:
    """Put `qty` away (split across bins if needed). With `location`, everything goes there.
    Returns (bin row, units put there) for each bin used."""
    if qty <= 0:
        raise StockError("quantity must be positive")
    plan = [(location, qty)] if location else put_away_plan(db, warehouse, product, qty)
    rows = []
    for loc, take in plan:
        stock = stock_row(db, loc.id, product.id, lock=True)
        stock.on_hand += take
        record_movement(db, stock, take, kind, actor=actor, user=user, reference=reference, note=note)
        rows.append((stock, take))
    return rows


def transfer(db: Session, product: Product, src: Location, dst: Location, qty: int, *, actor: str,
             user: User | None = None, note: str | None = None) -> str:
    """Move available (unpromised) units between bins, in one site or across sites. Writes one
    movement out and one in under a shared TRF reference, so the ledger always balances."""
    if qty <= 0:
        raise StockError("quantity must be positive")
    if src.id == dst.id:
        raise StockError("pick a different destination bin")
    # lock in id order so two opposite transfers can't deadlock
    first, second = sorted([src.id, dst.id])
    rows = {lid: stock_row(db, lid, product.id, lock=True) for lid in (first, second)}
    out, into = rows[src.id], rows[dst.id]
    if out.available < qty:
        raise StockError(f"only {out.available} × {product.sku} in {src.code} can move "
                         f"({out.reserved} are promised to orders)")
    others = bin_load(db, [dst.id]).get(dst.id, 0)
    if dst.capacity is not None and others + qty > dst.capacity:
        raise StockError(f"{dst.code} holds at most {dst.capacity} units and already has {others}")
    seq = (db.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.kind == "transfer")) or 0) // 2 + 1
    ref = f"TRF-{seq:05d}"
    out.on_hand -= qty
    into.on_hand += qty
    record_movement(db, out, -qty, "transfer", actor=actor, user=user, reference=ref, note=note)
    record_movement(db, into, qty, "transfer", actor=actor, user=user, reference=ref, note=note)
    return ref


def adjust(db: Session, stock: Stock, counted: int, *, kind: str, actor: str, user: User | None = None,
           note: str | None = None, reference: str | None = None, reason: str | None = None) -> int:
    """Set a bin's on-hand to `counted`. Low level: callers that may drop stock below what's
    reserved should use `services.counting.apply_count`, which also re-plans affected orders."""
    if counted < 0:
        raise StockError("a count can't be negative")
    delta = counted - stock.on_hand
    if delta:
        stock.on_hand = counted
        record_movement(db, stock, delta, kind, actor=actor, user=user, note=note, reference=reference, reason=reason)
    return delta


def reserve(db: Session, warehouse_id: int, product_id: int, qty: int) -> list[tuple[Stock, int]]:
    """Reserve `qty` in one warehouse, fullest bins first. Rows are locked (Postgres) so two
    orders can't promise the same units."""
    rows = list(db.scalars(
        select(Stock).join(Location, Stock.location_id == Location.id)
        .where(Location.warehouse_id == warehouse_id, Stock.product_id == product_id, Stock.on_hand > Stock.reserved)
        .order_by((Stock.on_hand - Stock.reserved).desc(), Stock.id)
        .with_for_update().execution_options(populate_existing=True)
    ))
    if sum(r.available for r in rows) < qty:
        raise StockError("not enough stock")
    picks, remaining = [], qty
    for row in rows:
        take = min(remaining, row.available)
        if take:
            row.reserved += take
            picks.append((row, take))
            remaining -= take
        if not remaining:
            break
    return picks


def release(db: Session, location_id: int, product_id: int, qty: int) -> None:
    stock = stock_row(db, location_id, product_id, lock=True, create=False)
    if stock:
        stock.reserved = max(0, stock.reserved - qty)
        emit(db, "stock", warehouse_id=None, product_id=product_id)
