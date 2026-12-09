"""Shrink: stock that went missing (or turned up) between what the system expected and what was
on the shelf, in units and money, over a period.

Where the numbers come from
- Stock corrections: ledger rows written when a count, a shelf camera, a short pick or a manual
  adjustment changed a bin's quantity. Negative = lost, positive = found. Receipts, picks,
  transfers and returns are ordinary stock flow, not shrink, so they're left out.
- Written off before reaching a shelf: units that arrived broken on a delivery and units from
  customer returns that were scrapped. They never entered stock, so they aren't in the ledger,
  but they still cost money.
Money is at today's unit cost.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import (Location, POLine, Product, PurchaseOrder, ReturnLine, ReturnOrder, Stock, StockMovement,
                      Warehouse)
from . import counting

CORRECTION_KINDS = ("count", "vision", "adjustment")
REASON_LABELS = {**counting.REASONS, "camera": "Shelf camera", "short_pick": "Short pick", "import": "Imported count",
                 "approved": "Approved count", None: "No reason given"}


def reason_label(reason: str | None) -> str:
    return REASON_LABELS.get(reason, reason.replace("_", " ").capitalize() if reason else "No reason given")


def _bucket() -> dict:
    return {"lost_units": 0, "lost_value": 0.0, "found_units": 0, "found_value": 0.0, "corrections": 0}


def _add(b: dict, delta: int, cost: float) -> None:
    b["corrections"] += 1
    if delta < 0:
        b["lost_units"] += -delta
        b["lost_value"] += -delta * cost
    else:
        b["found_units"] += delta
        b["found_value"] += delta * cost


def _out(b: dict) -> dict:
    return {**b, "lost_value": round(b["lost_value"], 2), "found_value": round(b["found_value"], 2),
            "net_units": b["found_units"] - b["lost_units"], "net_value": round(b["found_value"] - b["lost_value"], 2)}


def build(db: Session, days: int, warehouse_id: int | None = None) -> dict:
    now = utcnow()
    today = now.date()
    since = now - timedelta(days=days)
    day_list = [today - timedelta(days=days - 1 - i) for i in range(days)]
    products = {p.id: p for p in db.scalars(select(Product))}
    sites = {w.id: w.code for w in db.scalars(select(Warehouse).order_by(Warehouse.code))}
    cost = lambda pid: products[pid].unit_cost if pid in products else 0.0  # noqa: E731

    q = (select(StockMovement, Location.code).join(Location, StockMovement.location_id == Location.id)
         .where(StockMovement.created_at >= since, StockMovement.kind.in_(CORRECTION_KINDS), StockMovement.delta != 0)
         .order_by(StockMovement.created_at))
    if warehouse_id:
        q = q.where(StockMovement.warehouse_id == warehouse_id)

    total, by_reason, by_site = _bucket(), defaultdict(_bucket), defaultdict(_bucket)
    by_product: dict = defaultdict(lambda: {**_bucket(), "reasons": defaultdict(int)})
    by_day: dict = defaultdict(_bucket)
    losses = []
    for m, loc_code in db.execute(q):
        c = cost(m.product_id)
        for b in (total, by_reason[m.reason], by_site[m.warehouse_id], by_product[m.product_id], by_day[m.created_at.date()]):
            _add(b, m.delta, c)
        if m.delta < 0:
            by_product[m.product_id]["reasons"][m.reason] += -m.delta
            losses.append((m, loc_code, -m.delta * c))

    stock_q = select(func.coalesce(func.sum(Stock.on_hand * Product.unit_cost), 0)).join(Product, Stock.product_id == Product.id)
    if warehouse_id:
        stock_q = stock_q.join(Location, Stock.location_id == Location.id).where(Location.warehouse_id == warehouse_id)
    stock_value = float(db.scalar(stock_q) or 0)

    # written off before reaching a shelf
    dmg_q = (select(POLine.product_id, POLine.damaged_qty).join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
             .where(POLine.damaged_qty > 0, func.coalesce(PurchaseOrder.received_at, PurchaseOrder.created_at) >= since))
    scrap_q = (select(ReturnLine.product_id, ReturnLine.scrapped_qty).join(ReturnOrder, ReturnLine.return_id == ReturnOrder.id)
               .where(ReturnLine.scrapped_qty > 0, ReturnOrder.status == "received", ReturnOrder.received_at >= since))
    if warehouse_id:
        dmg_q = dmg_q.where(PurchaseOrder.warehouse_id == warehouse_id)
        scrap_q = scrap_q.where(ReturnOrder.warehouse_id == warehouse_id)
    damaged = db.execute(dmg_q).all()
    scrapped = db.execute(scrap_q).all()
    written_off = {
        "damaged_on_delivery": {"units": sum(q for _, q in damaged), "value": round(sum(q * cost(p) for p, q in damaged), 2)},
        "scrapped_returns": {"units": sum(q for _, q in scrapped), "value": round(sum(q * cost(p) for p, q in scrapped), 2)},
    }

    top = sorted(by_product.items(), key=lambda kv: (kv[1]["found_value"] - kv[1]["lost_value"], -kv[1]["lost_units"]))
    products_out = []
    for pid, b in top:
        if not b["lost_units"]:
            break
        main = max(b["reasons"].items(), key=lambda kv: kv[1])[0] if b["reasons"] else None
        products_out.append({"product_id": pid, "sku": products[pid].sku, "name": products[pid].name,
                             "main_reason": reason_label(main), **_out({k: v for k, v in b.items() if k != "reasons"})})
        if len(products_out) == 10:
            break

    lost_value = total["lost_value"]
    return {
        "days": days, "warehouse_id": warehouse_id, "generated_at": now.isoformat() + "Z",
        "summary": {**_out(total), "stock_value": round(stock_value, 2),
                    "shrink_pct": round(100 * lost_value / stock_value, 2) if stock_value else None,
                    "written_off_value": round(sum(w["value"] for w in written_off.values()), 2)},
        "by_reason": sorted(({"reason": r or "none", "label": reason_label(r), **_out(b)} for r, b in by_reason.items()),
                            key=lambda x: (x["net_value"], -x["lost_units"])),
        "by_site": [{"warehouse_id": w, "warehouse": code, **_out(by_site[w])} for w, code in sites.items()
                    if not warehouse_id or w == warehouse_id],
        "products": products_out,
        "trend": [{"day": d.isoformat(), "lost_value": round(by_day[d]["lost_value"], 2),
                   "found_value": round(by_day[d]["found_value"], 2)} for d in day_list],
        "largest_losses": [{"at": m.created_at.isoformat() + "Z", "sku": products[m.product_id].sku,
                            "name": products[m.product_id].name, "warehouse": sites.get(m.warehouse_id), "location": loc,
                            "units": -m.delta, "value": round(v, 2), "reason": reason_label(m.reason),
                            "kind": m.kind, "reference": m.reference, "actor": m.actor}
                           for m, loc, v in sorted(losses, key=lambda x: -x[2])[:10]],
        "written_off": written_off,
    }
