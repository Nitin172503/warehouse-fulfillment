"""Stock operations. Every change updates `Stock` and appends a `StockMovement` in one transaction."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..db import emit
from ..models import Location, Product, Stock, StockLot, StockMovement, User, Warehouse
from . import lots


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
    expired = lots.expired_by_bin(db, product_ids=product_ids)
    if expired:  # expired units can't be promised: take them off, bin by bin
        rows = db.execute(select(Location.warehouse_id, Stock.location_id, Stock.product_id, Stock.on_hand, Stock.reserved)
                          .join(Location, Stock.location_id == Location.id)
                          .where(Stock.product_id.in_({p for _, p in expired})))
        for wid, lid, pid, on_hand, reserved in rows:
            gone = expired.get((lid, pid), 0)
            if gone and wid in out and pid in out[wid]:
                before = max(0, on_hand - reserved)
                out[wid][pid] -= before - max(0, on_hand - reserved - gone)
    return out


def usable(stock: Stock, expired: int = 0) -> int:
    """Units in a bin that can still be promised: not reserved and not expired."""
    return max(0, stock.on_hand - stock.reserved - expired)


def record_movement(db: Session, stock: Stock, delta: int, kind: str, *, actor: str, user: User | None = None,
                    reference: str | None = None, note: str | None = None, reason: str | None = None,
                    lot: tuple[str, date | None] | None = None,
                    from_lot: StockLot | None = None) -> list[tuple[StockLot | None, int]]:
    """Append to the ledger after `stock.on_hand` has been changed by `delta`. Lots follow along:
    `lot` (code, expiry) says which lot incoming units belong to; outgoing units are taken from the
    bin's lots (see services.lots), or from `from_lot` when the caller knows. A change that spans
    several lots is written as one ledger row per lot. Returns (lot or None, signed units) per row."""
    if not delta:
        return []
    loc = stock.location or db.get(Location, stock.location_id)
    if delta > 0:
        pieces = [(lots.add(db, stock, delta, lot[0], lot[1]) if lot else None, delta)]
    else:
        pieces = [(l, -n) for l, n in lots.take(db, stock, -delta, kind=kind, on_hand_before=stock.on_hand - delta,
                                                 lot=from_lot)]
    for l, d in pieces:
        db.add(StockMovement(warehouse_id=loc.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                             delta=d, kind=kind, reason=reason, reference=reference, note=note, actor=actor,
                             user_id=user.id if user else None, lot_id=l.id if l else None))
    emit(db, "stock", warehouse_id=loc.warehouse_id, product_id=stock.product_id)
    return pieces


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
            note: str | None = None, lot: tuple[str, date | None] | None = None) -> list[tuple[Stock, int]]:
    """Put `qty` away (split across bins if needed). With `location`, everything goes there.
    Returns (bin row, units put there) for each bin used."""
    if qty <= 0:
        raise StockError("quantity must be positive")
    plan = [(location, qty)] if location else put_away_plan(db, warehouse, product, qty)
    rows = []
    for loc, take in plan:
        stock = stock_row(db, loc.id, product.id, lock=True)
        stock.on_hand += take
        record_movement(db, stock, take, kind, actor=actor, user=user, reference=reference, note=note, lot=lot)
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
    seq = (db.scalar(select(func.count(func.distinct(StockMovement.reference))).where(StockMovement.kind == "transfer")) or 0) + 1
    ref = f"TRF-{seq:05d}"
    out.on_hand -= qty
    into.on_hand += qty
    # the lots travel with the units (soonest expiry first)
    for l, d in record_movement(db, out, -qty, "transfer", actor=actor, user=user, reference=ref, note=note):
        record_movement(db, into, -d, "transfer", actor=actor, user=user, reference=ref, note=note,
                        lot=(l.lot_code, l.expiry_date) if l else None)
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
    ids = [r.location_id for r in rows]
    expired = lots.expired_by_bin(db, location_ids=ids, product_ids=[product_id])
    soonest = lots.earliest_expiry_by_bin(db, ids, product_id)
    if soonest:  # oldest stock first (FEFO); bins without dated lots after, fullest first as before
        rows.sort(key=lambda r: (r.location_id not in soonest, soonest.get(r.location_id, date.max)))
    room_in = {r.id: usable(r, expired.get((r.location_id, product_id), 0)) for r in rows}
    if sum(room_in.values()) < qty:
        raise StockError("not enough stock")
    picks, remaining = [], qty
    for row in rows:
        take = min(remaining, room_in[row.id])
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
