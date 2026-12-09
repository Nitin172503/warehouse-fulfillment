"""Lots and expiry dates.

A bin's stock of a product may be split into lots (batch code + expiry date). Lots never add up to
more than the bin's on-hand; the rest is stock without a known lot. Every stock change goes through
`inventory.record_movement`, which calls into here so the lots always follow the stock:

- receiving a tracked product creates or tops up a lot;
- picks and transfers take the lot that expires soonest first (FEFO), never an expired lot unless
  nothing else is left;
- losses (counts, cameras, short picks, adjustments) take units without a lot first, then the
  soonest-expiring lot: if we don't know which units went missing, we don't invent a lot for them;
- expired units are never promised to orders, and a manager writes them off.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Location, Stock, StockLot

FEFO_KINDS = {"pick", "transfer"}


class LotError(ValueError):
    pass


def today() -> date:
    return utcnow().date()


def lots_in(db: Session, stock: Stock, *, lock: bool = False) -> list[StockLot]:
    """The bin's non-empty lots, soonest expiry first (lots without a date last)."""
    q = (select(StockLot).where(StockLot.location_id == stock.location_id, StockLot.product_id == stock.product_id,
                                StockLot.qty > 0)
         .order_by(StockLot.expiry_date.is_(None), StockLot.expiry_date, StockLot.id))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return list(db.scalars(q))


def add(db: Session, stock: Stock, qty: int, lot_code: str, expiry: date | None) -> StockLot:
    code = (lot_code or "").strip()[:40]
    if not code:
        raise LotError("a lot needs a code")
    lot = db.scalar(select(StockLot).where(StockLot.location_id == stock.location_id,
                                           StockLot.product_id == stock.product_id, StockLot.lot_code == code)
                    .with_for_update().execution_options(populate_existing=True))
    if lot is None:
        lot = StockLot(location_id=stock.location_id, product_id=stock.product_id, lot_code=code, expiry_date=expiry,
                       qty=0, received_at=utcnow())
        db.add(lot)
    elif lot.qty > 0 and expiry and lot.expiry_date and lot.expiry_date != expiry:
        raise LotError(f"lot {code} is already in this bin with expiry {lot.expiry_date.isoformat()}, "
                       f"not {expiry.isoformat()}: check the label or use a different lot code")
    elif expiry and (lot.qty == 0 or lot.expiry_date is None):
        lot.expiry_date = expiry
    lot.qty += qty
    db.flush()
    return lot


def take(db: Session, stock: Stock, qty: int, *, kind: str, on_hand_before: int,
         lot: StockLot | None = None) -> list[tuple[StockLot | None, int]]:
    """Decide which lots `qty` units leave from and reduce them. Returns (lot or None, units);
    None means units without a lot."""
    if qty <= 0:
        return []
    if lot is not None:  # the caller says exactly which lot (write-offs)
        n = min(qty, lot.qty)
        lot.qty -= n
        return [(lot, n)] + ([(None, qty - n)] if qty > n else [])
    lots = lots_in(db, stock, lock=True)
    if not lots:
        return [(None, qty)]
    untracked = max(0, on_hand_before - sum(l.qty for l in lots))
    now = today()
    fresh = [l for l in lots if l.expiry_date is None or l.expiry_date >= now]
    expired = [l for l in lots if l.expiry_date is not None and l.expiry_date < now]
    if kind in FEFO_KINDS:
        order: list[StockLot | None] = [*fresh, None, *expired]
    else:
        order = [None, *lots]
    pieces, left = [], qty
    for src in order:
        if not left:
            break
        have = untracked if src is None else src.qty
        n = min(left, have)
        if n <= 0:
            continue
        if src is None:
            untracked -= n
        else:
            src.qty -= n
        pieces.append((src, n))
        left -= n
    if left:  # on-hand was already short of the lots (shouldn't happen): record the rest as no lot
        pieces.append((None, left))
    return pieces


def expired_by_bin(db: Session, *, location_ids: list[int] | None = None,
                   product_ids: list[int] | None = None) -> dict[tuple[int, int], int]:
    """{(location_id, product_id): expired units still on the shelf}."""
    q = (select(StockLot.location_id, StockLot.product_id, func.sum(StockLot.qty))
         .where(StockLot.qty > 0, StockLot.expiry_date < today())
         .group_by(StockLot.location_id, StockLot.product_id))
    if location_ids is not None:
        q = q.where(StockLot.location_id.in_(location_ids))
    if product_ids is not None:
        q = q.where(StockLot.product_id.in_(product_ids))
    return {(l, p): int(n or 0) for l, p, n in db.execute(q)}


def earliest_expiry_by_bin(db: Session, location_ids: list[int], product_id: int) -> dict[int, date]:
    """Soonest non-expired expiry per bin, so orders take the oldest stock first."""
    if not location_ids:
        return {}
    q = (select(StockLot.location_id, func.min(StockLot.expiry_date))
         .where(StockLot.location_id.in_(location_ids), StockLot.product_id == product_id, StockLot.qty > 0,
                StockLot.expiry_date >= today())
         .group_by(StockLot.location_id))
    return {l: d for l, d in db.execute(q) if d is not None}


def untracked_units(db: Session, product_ids: list[int]) -> dict[int, int]:
    """Units of tracked products that have no lot (stock from before tracking began, or found later)."""
    if not product_ids:
        return {}
    on_hand = defaultdict(int, {p: int(n or 0) for p, n in db.execute(
        select(Stock.product_id, func.sum(Stock.on_hand)).where(Stock.product_id.in_(product_ids)).group_by(Stock.product_id))})
    in_lots = defaultdict(int, {p: int(n or 0) for p, n in db.execute(
        select(StockLot.product_id, func.sum(StockLot.qty)).where(StockLot.product_id.in_(product_ids), StockLot.qty > 0)
        .group_by(StockLot.product_id))})
    return {p: max(0, on_hand[p] - in_lots[p]) for p in product_ids}


def status_of(expiry: date | None, warn_days: int) -> tuple[str, int | None]:
    if expiry is None:
        return "no_date", None
    left = (expiry - today()).days
    return ("expired" if left < 0 else "soon" if left <= warn_days else "ok"), left


def location_of(db: Session, lot: StockLot) -> Location:
    return lot.location or db.get(Location, lot.location_id)


def write_off(db: Session, lot_ids: list[int], *, user, note: str | None = None) -> dict:
    """Take expired lots off the shelf: stock goes down, the ledger says 'expired' (so the shrink
    report counts it), and any order that was counting on those units is re-planned."""
    from .. import audit
    from ..db import emit
    from . import counting, inventory

    chosen = list(db.scalars(select(StockLot).where(StockLot.id.in_(lot_ids)).order_by(StockLot.id)))
    if not chosen or len(chosen) != len(set(lot_ids)):
        raise LotError("some of those lots don't exist")
    now = today()
    if fresh := [l.lot_code for l in chosen if l.expiry_date is None or l.expiry_date >= now]:
        raise LotError(f"only expired lots can be written off here; not expired: {', '.join(fresh)}")
    actor = audit.actor_of(user)
    units = value = 0
    sites = set()
    for lot in chosen:
        stock = inventory.stock_row(db, lot.location_id, lot.product_id, lock=True)
        db.refresh(lot, with_for_update=True)
        n = min(lot.qty, stock.on_hand)
        if n <= 0:
            continue
        stock.on_hand -= n
        inventory.record_movement(db, stock, -n, "adjustment", actor=actor, user=user, reason="expired",
                                  reference=f"LOT {lot.lot_code}", note=note or f"expired {lot.expiry_date.isoformat()}",
                                  from_lot=lot)
        counting.protect_reservations(db, stock, actor=actor, why="expired stock written off")
        units += n
        value += n * (lot.product.unit_cost if lot.product else 0)
        sites.add(location_of(db, lot).warehouse_id)
    if units:
        audit.record(db, "lot.write_off", "lot", ",".join(l.lot_code for l in chosen)[:40],
                     f"{actor.removeprefix('user:')} wrote off {units} expired units from {len(chosen)} lot"
                     f"{'s' if len(chosen) != 1 else ''} (${value:,.2f})", user=user, level="warning",
                     lots=[l.id for l in chosen], units=units, value=round(value, 2))
        for wid in sites:
            emit(db, "stock", warehouse_id=wid, product_id=None)
    return {"lots": len(chosen), "units": units, "value": round(value, 2)}
