"""Purchase orders: draft → ordered (manager approval) → received (stock put away)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..db import emit, utcnow
from ..models import Location, POLine, Product, PurchaseOrder, User, Warehouse
from . import fulfillment, inventory


class POError(ValueError):
    pass


def load_po(db: Session, po_id: int) -> PurchaseOrder | None:
    return db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id)
                     .options(selectinload(PurchaseOrder.lines).selectinload(POLine.product)))


def create_po(db: Session, warehouse: Warehouse, lines: list[tuple[int, int]], *, user: User | None,
              supplier: str = "Default supplier", source: str = "manual", reason: str | None = None,
              actor: str | None = None) -> PurchaseOrder:
    merged: dict[int, int] = defaultdict(int)
    for pid, qty in lines:
        if qty <= 0:
            raise POError("quantities must be at least 1")
        merged[pid] += qty
    if not merged:
        raise POError("a purchase order needs at least one line")
    known = set(db.scalars(select(Product.id).where(Product.id.in_(list(merged)))))
    if missing := [p for p in merged if p not in known]:
        raise POError(f"unknown product id(s): {missing}")
    po = PurchaseOrder(warehouse_id=warehouse.id, supplier=supplier.strip() or "Default supplier", source=source,
                       reason=reason, created_by_id=user.id if user else None,
                       lines=[POLine(product_id=p, qty=q) for p, q in merged.items()])
    db.add(po)
    db.flush()
    po.number = f"PO-{po.id:05d}"
    who = "Replenishment agent drafted" if source == "agent" else "Drafted"
    audit.record(db, "po.create", "purchase_order", po.number,
                 f"{who} {po.number} for {warehouse.code}: {sum(merged.values())} units" + (f". {reason}" if reason else ""),
                 user=user, actor=actor)
    emit(db, "purchase_order", id=po.id)
    return po


def approve(db: Session, po: PurchaseOrder, user: User | None, *, actor: str | None = None,
            note: str | None = None) -> None:
    if po.status != "draft":
        raise POError(f"{po.number} is {po.status}, not a draft")
    lead = max((line.product.lead_time_days for line in po.lines), default=3)
    po.status, po.ordered_at = "ordered", utcnow()
    po.expected_date = (utcnow() + timedelta(days=lead)).date()
    audit.record(db, "po.approve", "purchase_order", po.number,
                 f"{po.number} approved and sent to {po.supplier}; expected {po.expected_date}"
                 + (f" ({note})" if note else ""), user=user, actor=actor)
    emit(db, "purchase_order", id=po.id)


def cancel(db: Session, po: PurchaseOrder, user: User) -> None:
    if po.status not in ("draft", "ordered"):
        raise POError(f"{po.number} is {po.status} and can't be cancelled")
    po.status = "cancelled"
    audit.record(db, "po.cancel", "purchase_order", po.number, f"{po.number} cancelled", user=user)
    emit(db, "purchase_order", id=po.id)


def outstanding(line: POLine) -> int:
    """Units still expected on a line: neither put away nor turned back as damaged."""
    return max(0, line.qty - line.received_qty - line.damaged_qty)


def receive(db: Session, po: PurchaseOrder, quantities: dict[int, int] | None, *, user: User | None,
            actor: str | None = None, damaged: dict[int, int] | None = None,
            location: Location | None = None, lots: dict[int, tuple[str | None, date | None]] | None = None) -> dict:
    """Receive a delivery against the PO.

    `quantities` maps PO line id → good units arrived (default: everything outstanding); those go on
    the shelves. `damaged` maps PO line id → units that arrived broken; they're recorded on the line
    but never stocked. With `location`, every good unit goes to that bin instead of the automatic
    put-away plan. `lots` maps PO line id → (lot code, expiry date); products that track expiry
    need an expiry date (the lot code defaults to the PO number). The PO is complete once every
    line is fully accounted for.
    """
    if po.status != "ordered":
        raise POError(f"{po.number} must be ordered before it can be received (it is {po.status})")
    warehouse = db.get(Warehouse, po.warehouse_id)
    if location is not None and location.warehouse_id != warehouse.id:
        raise POError(f"bin {location.code} isn't at {warehouse.code}, where {po.number} is being delivered")
    who = actor or audit.actor_of(user)
    known = {l.id for l in po.lines}
    for given in (quantities or {}, damaged or {}):
        if unknown := [i for i in given if i not in known]:
            raise POError(f"line(s) {unknown} aren't on {po.number}")
    for line in po.lines:  # check everything before anything is put away
        asked = (quantities or {}).get(line.id, 0) + (damaged or {}).get(line.id, 0)
        if min((quantities or {}).get(line.id, 0), (damaged or {}).get(line.id, 0)) < 0:
            raise POError("quantities can't be negative")
        if asked > outstanding(line):
            raise POError(f"{line.product.sku}: only {outstanding(line)} units are still expected on {po.number}")
        good_now = outstanding(line) - (damaged or {}).get(line.id, 0) if quantities is None else quantities.get(line.id, 0)
        if line.product.track_expiry and good_now > 0:
            expiry = (lots or {}).get(line.id, (None, None))[1]
            if expiry is None:
                raise POError(f"{line.product.sku} tracks expiry dates: enter the expiry date from the label")
            if expiry < utcnow().date():
                raise POError(f"{line.product.sku}: that expiry date ({expiry.isoformat()}) has already passed; "
                              "record the units as damaged instead of stocking them")
    total = broken = 0
    put_away: list[dict] = []
    for line in po.lines:
        left = outstanding(line)
        bad = min(max(0, (damaged or {}).get(line.id, 0)), left)
        good = (left - bad) if quantities is None else min(max(0, quantities.get(line.id, 0)), left - bad)
        if good:
            lot = None
            if line.product.track_expiry:
                code, expiry = (lots or {}).get(line.id, (None, None))
                lot = ((code or "").strip() or po.number, expiry)
            for stock, n in inventory.receive(db, warehouse, line.product, good, actor=who, user=user,
                                              reference=po.number, location=location, lot=lot):
                put_away.append({"sku": line.product.sku, "name": line.product.name,
                                 "location": (stock.location or db.get(Location, stock.location_id)).code, "qty": n,
                                 "lot": lot[0] if lot else None, "expiry": lot[1].isoformat() if lot and lot[1] else None})
            line.received_qty += good
            total += good
        if bad:
            line.damaged_qty += bad
            broken += bad
    if total == 0 and broken == 0:
        raise POError("nothing to receive")
    if all(outstanding(l) == 0 for l in po.lines):
        po.status, po.received_at = "received", utcnow()
    summary = f"Received {total} units on {po.number} at {warehouse.code}"
    if broken:
        summary += f"; {broken} arrived damaged and were not stocked"
    audit.record(db, "po.receive", "purchase_order", po.number,
                 summary + ("" if po.status == "received" else " (partial)"), user=user, actor=actor,
                 level="warning" if broken else "info")
    emit(db, "purchase_order", id=po.id)
    db.flush()
    if total:
        fulfillment.retry_backorders(db)
    return {"received": total, "damaged": broken, "put_away": put_away}


def close_short(db: Session, po: PurchaseOrder, user: User, note: str | None = None) -> int:
    """Stop waiting for the rest of a delivery (the supplier sent less than ordered). Returns the
    number of units written off as never arriving."""
    if po.status != "ordered":
        raise POError(f"{po.number} is {po.status}; only orders on the way can be closed short")
    if not any(l.received_qty or l.damaged_qty for l in po.lines):
        raise POError(f"nothing has arrived on {po.number} yet; cancel it instead")
    missing = sum(outstanding(l) for l in po.lines)
    po.status, po.received_at = "received", utcnow()
    audit.record(db, "po.close_short", "purchase_order", po.number,
                 f"{po.number} closed short: {missing} units never arrived from {po.supplier}"
                 + (f" ({note})" if note else ""), user=user, level="warning")
    emit(db, "purchase_order", id=po.id)
    return missing
