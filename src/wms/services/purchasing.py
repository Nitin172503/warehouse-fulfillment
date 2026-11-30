"""Purchase orders: draft → ordered (manager approval) → received (stock put away)."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..db import emit, utcnow
from ..models import POLine, Product, PurchaseOrder, User, Warehouse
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


def receive(db: Session, po: PurchaseOrder, quantities: dict[int, int] | None, *, user: User | None,
            actor: str | None = None) -> int:
    """Receive the delivery. `quantities` maps PO line id → units arrived (default: everything outstanding)."""
    if po.status != "ordered":
        raise POError(f"{po.number} must be ordered before it can be received (it is {po.status})")
    warehouse = db.get(Warehouse, po.warehouse_id)
    who = actor or audit.actor_of(user)
    total = 0
    for line in po.lines:
        outstanding = line.qty - line.received_qty
        qty = outstanding if quantities is None else min(max(0, quantities.get(line.id, 0)), outstanding)
        if qty:
            inventory.receive(db, warehouse, line.product, qty, actor=who, user=user, reference=po.number)
            line.received_qty += qty
            total += qty
    if total == 0:
        raise POError("nothing to receive")
    if all(l.received_qty >= l.qty for l in po.lines):
        po.status, po.received_at = "received", utcnow()
    audit.record(db, "po.receive", "purchase_order", po.number,
                 f"Received {total} units on {po.number} at {warehouse.code}"
                 + ("" if po.status == "received" else " (partial)"), user=user, actor=actor)
    emit(db, "purchase_order", id=po.id)
    db.flush()
    fulfillment.retry_backorders(db)
    return total
