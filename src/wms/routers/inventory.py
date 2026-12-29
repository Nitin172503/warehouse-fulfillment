"""Products, stock, bins, counts, transfers, the movement ledger, and CSV export/import."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db, utcnow
from ..models import (Allocation, Location, Order, POLine, Product, PurchaseOrder, Role, Stock, StockCount,
                      StockLot, StockMovement, User, Warehouse)
from ..schemas import AdjustIn, ImportIn, LocationUpdateIn, ProductIn, ProductUpdateIn, TransferIn, iso
from ..security import current_user, require
from ..services import counting, forecasting, inventory

router = APIRouter(prefix="/api", tags=["inventory & products"])


def product_out(p: Product) -> dict:
    return {"id": p.id, "sku": p.sku, "name": p.name, "unit_cost": p.unit_cost, "lead_time_days": p.lead_time_days,
            "service_level": p.service_level, "is_active": p.is_active, "track_expiry": p.track_expiry}


def count_out(c: StockCount, *, blind: bool = False) -> dict:
    """A count. `blind` hides the system number from people doing a cycle count."""
    out = {"id": c.id, "created_at": iso(c.created_at), "warehouse_id": c.warehouse_id, "warehouse": c.warehouse.code,
           "location_id": c.location_id, "location": c.location.code, "product_id": c.product_id, "sku": c.product.sku,
           "name": c.product.name, "source": c.source, "status": c.status, "priority_reason": c.priority_reason,
           "due_date": c.due_date.isoformat() if c.due_date else None, "recount_requested": c.first_count is not None,
           "counted": c.counted, "expected": c.expected, "variance": c.variance, "reason": c.reason, "note": c.note,
           "value": round((c.variance or 0) * c.product.unit_cost, 2),
           "counted_by": c.counted_by.name if c.counted_by else None, "counted_at": iso(c.counted_at),
           "decided_by": c.decided_by.name if c.decided_by else None, "decided_at": iso(c.decided_at),
           "decision_note": c.decision_note}
    if blind and c.status == "open":
        out["expected"] = None
    return out


def conflict_response(exc: counting.CountConflict) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": {"message": str(exc), "code": "count_conflict",
                                                             "current": exc.current, "expected": exc.expected}})


# --- products --------------------------------------------------------------------------------
@router.get("/products")
def list_products(include_inactive: bool = False, _: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Product).order_by(Product.sku)
    if not include_inactive:
        q = q.where(Product.is_active.is_(True))
    totals = dict(db.execute(select(Stock.product_id, func.sum(Stock.on_hand)).group_by(Stock.product_id)).all())
    return [{**product_out(p), "on_hand": int(totals.get(p.id) or 0)} for p in db.scalars(q)]


@router.post("/products", status_code=201)
def create_product(body: ProductIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    if db.scalar(select(Product).where(func.lower(Product.sku) == body.sku.lower())):
        raise HTTPException(409, f"SKU {body.sku} already exists.")
    p = Product(**body.model_dump())
    db.add(p)
    db.flush()
    audit.record(db, "product.create", "product", p.sku, f"Product {p.sku} ({p.name}) added", user=user)
    db.commit()
    return product_out(p)


@router.patch("/products/{product_id}")
def update_product(product_id: int, body: ProductUpdateIn, user: User = Depends(require(Role.manager)),
                   db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found.")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(p, k, v)
    if changes:
        audit.record(db, "product.update", "product", p.sku,
                     f"Product {p.sku} updated: {', '.join(f'{k}={v}' for k, v in changes.items())}", user=user)
    db.commit()
    return product_out(p)


@router.get("/products/{product_id}/detail")
def product_detail(product_id: int, days: int = Query(default=30, ge=7, le=180), _: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    """Everything about one product: bins, stock over time, movements, open orders and POs, counts."""
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found.")
    bins = _bins(db, product_id=p.id)
    on_hand = sum(b["on_hand"] for b in bins)
    # stock over time: walk the ledger backwards from today's total
    since = utcnow() - timedelta(days=days)
    daily = defaultdict(int)
    for created, delta in db.execute(select(StockMovement.created_at, StockMovement.delta)
                                     .where(StockMovement.product_id == p.id, StockMovement.created_at >= since)):
        daily[created.date()] += delta
    series: list[dict] = [{}] * (days + 1)
    level = on_hand
    today = utcnow().date()
    for i in range(days + 1):
        day = today - timedelta(days=i)
        series[days - i] = {"day": day.isoformat(), "on_hand": level}
        level -= daily.get(day, 0)
    open_orders = [{"order_id": o.id, "number": o.number, "customer": o.customer, "status": o.status,
                    "warehouse": w, "location": l, "qty": a.qty}
                   for a, o, w, l in db.execute(
                       select(Allocation, Order, Warehouse.code, Location.code)
                       .join(Order, Allocation.order_id == Order.id)
                       .join(Warehouse, Allocation.warehouse_id == Warehouse.id)
                       .join(Location, Allocation.location_id == Location.id)
                       .where(Allocation.product_id == p.id, Allocation.status == "reserved")
                       .order_by(Order.created_at).limit(50))]
    open_pos = [{"id": po.id, "number": po.number, "status": po.status, "warehouse": po.warehouse.code,
                 "qty": line.qty - line.received_qty, "source": po.source, "created_at": iso(po.created_at)}
                for line, po in db.execute(select(POLine, PurchaseOrder).join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
                                           .where(POLine.product_id == p.id, PurchaseOrder.status.in_(("draft", "ordered")))
                                           .order_by(PurchaseOrder.id.desc()))]
    counts = [count_out(c) for c in db.scalars(select(StockCount).where(StockCount.product_id == p.id)
                                               .order_by(StockCount.id.desc()).limit(20))]
    f7, sigma = forecasting.forecast_for(db, p.id, 7)
    lead, _ = forecasting.forecast_for(db, p.id, p.lead_time_days)
    reorder = [s for s in forecasting.suggestions(db) if s["product_id"] == p.id]
    available = sum(b["available"] for b in bins if b["online"])
    return {
        "product": product_out(p), "on_hand": on_hand, "reserved": sum(b["reserved"] for b in bins),
        "available": available, "stock_value": round(on_hand * p.unit_cost, 2),
        "forecast_7d": round(f7, 1), "days_of_cover": round(available / (f7 / 7), 1) if f7 > 0 else None,
        "lead_time_demand": round(lead, 1), "safety_factor": round(forecasting.z_for(p.service_level), 2),
        "bins": bins, "history": series, "open_orders": open_orders, "open_pos": open_pos, "counts": counts,
        "reorder": reorder, "movements": _movements(db, product_id=p.id, limit=25),
    }


# --- stock overview ---------------------------------------------------------------------------
@router.get("/inventory")
def inventory_overview(_: User = Depends(current_user), db: Session = Depends(get_db)):
    """Per product: stock per site, demand forecast, days of cover, status."""
    whs = list(db.scalars(select(Warehouse).order_by(Warehouse.code)))
    on_hand: dict[tuple[int, int], int] = defaultdict(int)
    for wid, pid, oh in db.execute(select(Location.warehouse_id, Stock.product_id, func.sum(Stock.on_hand))
                                   .join(Location, Stock.location_id == Location.id)
                                   .group_by(Location.warehouse_id, Stock.product_id)):
        on_hand[(wid, pid)] = int(oh or 0)
    avail = inventory.available_by_warehouse(db, online_only=False)
    on_order = forecasting.open_po_qty(db)
    rows = []
    for p in db.scalars(select(Product).where(Product.is_active.is_(True)).order_by(Product.sku)):
        f7, _ = forecasting.forecast_for(db, p.id, 7)
        per = {w.code: {"warehouse_id": w.id, "online": w.is_online, "on_hand": on_hand[(w.id, p.id)],
                        "available": avail.get(w.id, {}).get(p.id, 0), "on_order": on_order.get((w.id, p.id), 0)}
               for w in whs}
        available = sum(v["available"] for v in per.values() if v["online"])
        daily = f7 / 7
        cover = round(available / daily, 1) if daily > 0 else None
        status = "out" if available <= 0 else "low" if cover is not None and cover < p.lead_time_days else "ok"
        rows.append({**product_out(p), "warehouses": per, "available": available,
                     "on_hand": sum(v["on_hand"] for v in per.values()),
                     "reserved": sum(v["on_hand"] - v["available"] for v in per.values()),
                     "on_order": sum(v["on_order"] for v in per.values()),
                     "stock_value": round(sum(v["on_hand"] for v in per.values()) * p.unit_cost, 2),
                     "forecast_7d": round(f7, 1), "days_of_cover": cover, "status": status})
    return {"warehouses": [{"id": w.id, "code": w.code, "online": w.is_online} for w in whs], "items": rows}


@router.get("/inventory/alerts")
def inventory_alerts(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"alerts": counting.alerts(db), "accuracy": counting.accuracy(db), "settings": counting.get_settings(db),
            "reasons": [{"value": k, "label": v} for k, v in counting.REASONS.items()]}


def _bins(db: Session, *, warehouse_id: int | None = None, product_id: int | None = None,
          location_id: int | None = None) -> list[dict]:
    q = (select(Stock, Location, Product, Warehouse).join(Location, Stock.location_id == Location.id)
         .join(Product, Stock.product_id == Product.id).join(Warehouse, Location.warehouse_id == Warehouse.id))
    if warehouse_id:
        q = q.where(Location.warehouse_id == warehouse_id)
    if product_id:
        q = q.where(Stock.product_id == product_id)
    if location_id:
        q = q.where(Stock.location_id == location_id)
    rows = list(db.execute(q.order_by(Warehouse.code, Location.code)))
    load = inventory.bin_load(db, list({l.id for _, l, _, _ in rows}))
    return [{"stock_id": s.id, "warehouse_id": w.id, "warehouse": w.code, "online": w.is_online, "location_id": l.id,
             "location": l.code, "product_id": p.id, "sku": p.sku, "name": p.name, "on_hand": s.on_hand,
             "reserved": s.reserved, "available": s.available, "capacity": l.capacity, "bin_load": load.get(l.id, 0),
             "last_counted_at": iso(l.last_counted_at)}
            for s, l, p, w in rows]


@router.get("/inventory/bins")
def bins(warehouse_id: int | None = None, product_id: int | None = None, location_id: int | None = None,
         _: User = Depends(current_user), db: Session = Depends(get_db)):
    return _bins(db, warehouse_id=warehouse_id, product_id=product_id, location_id=location_id)


@router.get("/locations")
def locations(warehouse_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    """Every bin in a site with how full it is (for choosing a transfer destination)."""
    locs = list(db.scalars(select(Location).where(Location.warehouse_id == warehouse_id).order_by(Location.code)))
    load = inventory.bin_load(db, [l.id for l in locs])
    contents: dict[int, list[str]] = defaultdict(list)
    for lid, sku, oh in db.execute(select(Stock.location_id, Product.sku, Stock.on_hand).join(Product)
                                   .where(Stock.location_id.in_([l.id for l in locs]), Stock.on_hand > 0)):
        contents[lid].append(f"{sku} ×{oh}")
    return [{"id": l.id, "code": l.code, "capacity": l.capacity, "load": load.get(l.id, 0), "contents": contents[l.id],
             "last_counted_at": iso(l.last_counted_at)} for l in locs]


@router.patch("/locations/{location_id}")
def update_location(location_id: int, body: LocationUpdateIn, user: User = Depends(require(Role.manager)),
                    db: Session = Depends(get_db)):
    loc = db.get(Location, location_id)
    if not loc:
        raise HTTPException(404, "Bin not found.")
    load = inventory.bin_load(db, [loc.id]).get(loc.id, 0)
    if body.capacity is not None and body.capacity < load:
        raise HTTPException(409, f"{loc.code} already holds {load} units; capacity can't be lower than that.")
    before, loc.capacity = loc.capacity, body.capacity
    audit.record(db, "location.update", "location", loc.code,
                 f"{loc.code} capacity {before if before is not None else 'unlimited'} → "
                 f"{body.capacity if body.capacity is not None else 'unlimited'}", user=user)
    db.commit()
    return {"id": loc.id, "code": loc.code, "capacity": loc.capacity, "load": load}


@router.get("/inventory/lookup")
def lookup(code: str = Query(min_length=1, max_length=60), _: User = Depends(current_user), db: Session = Depends(get_db)):
    """Resolve a scanned or typed code: a SKU, or a bin as SITE-BIN / SITE/BIN / BIN."""
    raw = code.strip().upper()
    p = db.scalar(select(Product).where(func.upper(Product.sku) == raw))
    if p:
        return {"type": "product", "product_id": p.id, "label": f"{p.sku} · {p.name}"}
    for sep in ("/", " ", ":", "-"):
        site, _, binc = raw.partition(sep)
        if binc:
            loc = db.scalar(select(Location).join(Warehouse).where(Warehouse.code == site, Location.code == binc))
            if loc:
                return {"type": "bin", "location_id": loc.id, "warehouse_id": loc.warehouse_id, "label": f"{site} · {loc.code}"}
    locs = list(db.scalars(select(Location).where(Location.code == raw)))
    if len(locs) == 1:
        return {"type": "bin", "location_id": locs[0].id, "warehouse_id": locs[0].warehouse_id, "label": locs[0].code}
    matches = list(db.scalars(select(Product).where(or_(Product.sku.ilike(f"%{raw}%"), Product.name.ilike(f"%{code.strip()}%")))
                              .limit(8)))
    if len(locs) > 1:
        raise HTTPException(404, f"Bin {raw} exists in several sites; scan it with the site, e.g. {locs[0].warehouse.code}-{raw}.")
    if matches:
        return {"type": "matches", "items": [{"product_id": m.id, "label": f"{m.sku} · {m.name}"} for m in matches]}
    raise HTTPException(404, f"Nothing found for “{code.strip()}”.")


# --- changing stock ---------------------------------------------------------------------------
@router.post("/inventory/adjust")
def adjust(body: AdjustIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    """Record a count for a bin. Send `expected` (the number you saw) so a change made meanwhile
    isn't overwritten; any difference needs a `reason`; large differences wait for a manager."""
    loc, product = db.get(Location, body.location_id), db.get(Product, body.product_id)
    if not loc or not product:
        raise HTTPException(404, "Bin or product not found.")
    try:
        count, outcome = counting.submit_manual(db, loc, product, body.counted, user=user, expected=body.expected,
                                                reason=body.reason, note=body.note)
    except counting.CountConflict as exc:
        db.rollback()
        return conflict_response(exc)
    db.commit()
    stock = inventory.stock_row(db, loc.id, product.id)
    return {"ok": True, "outcome": outcome, "delta": count.variance if outcome == "applied" else 0,
            "variance": count.variance, "on_hand": stock.on_hand, "count": count_out(count)}


@router.post("/inventory/transfer")
def transfer(body: TransferIn, user: User = Depends(require(Role.operator)), db: Session = Depends(get_db)):
    product = db.get(Product, body.product_id)
    src, dst = db.get(Location, body.from_location_id), db.get(Location, body.to_location_id)
    if not product or not src or not dst:
        raise HTTPException(404, "Product or bin not found.")
    ref = inventory.transfer(db, product, src, dst, body.qty, actor=audit.actor_of(user), user=user, note=body.note)
    sites = f"{src.warehouse.code} {src.code} → {dst.warehouse.code} {dst.code}"
    audit.record(db, "stock.transfer", "product", product.sku, f"{user.email} moved {body.qty} × {product.sku}: {sites}"
                 + (f" ({body.note})" if body.note else ""), user=user, reference=ref)
    db.flush()
    if src.warehouse_id != dst.warehouse_id:
        from ..services import fulfillment

        fulfillment.retry_backorders(db)
    db.commit()
    return {"ok": True, "reference": ref}


def _movements(db: Session, *, product_id: int | None = None, warehouse_id: int | None = None, kind: str | None = None,
               actor: str | None = None, reason: str | None = None, q: str | None = None, since: datetime | None = None,
               until: datetime | None = None, before_id: int | None = None, limit: int = 100, guest: bool = False) -> list[dict]:
    query = (select(StockMovement, Location.code, Product.sku, Product.name, Warehouse.code, StockLot.lot_code, StockLot.expiry_date)
             .join(Location, StockMovement.location_id == Location.id)
             .join(Product, StockMovement.product_id == Product.id)
             .join(Warehouse, StockMovement.warehouse_id == Warehouse.id)
             .outerjoin(StockLot, StockMovement.lot_id == StockLot.id))
    if product_id:
        query = query.where(StockMovement.product_id == product_id)
    if warehouse_id:
        query = query.where(StockMovement.warehouse_id == warehouse_id)
    if kind:
        query = query.where(StockMovement.kind.in_(kind.split(",")))
    if reason:
        query = query.where(StockMovement.reason == reason)
    if actor and not guest:
        query = query.where(StockMovement.actor.ilike(f"%{actor}%"))
    if q:
        like = f"%{q}%"
        query = query.where(or_(Product.sku.ilike(like), Product.name.ilike(like), Location.code.ilike(like),
                                StockMovement.reference.ilike(like), StockLot.lot_code.ilike(like),
                                *([] if guest else [StockMovement.note.ilike(like)])))
    if since:
        query = query.where(StockMovement.created_at >= since)
    if until:
        query = query.where(StockMovement.created_at < until)
    if before_id:
        query = query.where(StockMovement.id < before_id)
    return [{"id": m.id, "created_at": iso(m.created_at), "warehouse": wcode, "location": lcode, "product_id": m.product_id,
             "sku": sku, "name": name, "delta": m.delta, "kind": m.kind, "reason": m.reason, "reference": m.reference,
             "note": m.note, "actor": m.actor, "lot": lot, "expiry_date": expiry.isoformat() if expiry else None}
            for m, lcode, sku, name, wcode, lot, expiry in db.execute(query.order_by(StockMovement.id.desc()).limit(limit))]


@router.get("/inventory/movements")
def movements(product_id: int | None = None, warehouse_id: int | None = None, kind: str | None = None,
              actor: str | None = Query(default=None, max_length=80), reason: str | None = None,
              q: str | None = Query(default=None, max_length=80), since: datetime | None = None,
              until: datetime | None = None, before_id: int | None = None,
              limit: int = Query(default=100, ge=1, le=500), me: User = Depends(current_user), db: Session = Depends(get_db)):
    """The stock ledger, newest first. Page with `before_id` (the last id you received)."""
    return _movements(db, product_id=product_id, warehouse_id=warehouse_id, kind=kind, actor=actor, reason=reason, q=q,
                      since=since, until=until, before_id=before_id, limit=limit, guest=me.is_guest)


# --- CSV --------------------------------------------------------------------------------------
def _csv(name: str, header: list[str], rows) -> StreamingResponse:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}-{stamp}.csv"'})


@router.get("/inventory/export")
def export(what: str = Query(default="stock", pattern="^(stock|bins|movements)$"), _: User = Depends(current_user),
           db: Session = Depends(get_db)):
    """Download stock per product, stock per bin, or the last 5,000 movements as CSV."""
    if what == "bins":
        return _csv("bins", ["warehouse", "location", "sku", "name", "on_hand", "reserved", "available", "capacity", "last_counted_at"],
                    ([b["warehouse"], b["location"], b["sku"], b["name"], b["on_hand"], b["reserved"], b["available"],
                      b["capacity"] if b["capacity"] is not None else "", b["last_counted_at"] or ""] for b in _bins(db)))
    if what == "movements":
        return _csv("movements", ["time", "warehouse", "location", "sku", "change", "type", "reason", "reference", "note", "by"],
                    ([m["created_at"], m["warehouse"], m["location"], m["sku"], m["delta"], m["kind"], m["reason"] or "",
                      m["reference"] or "", m["note"] or "", m["actor"]] for m in _movements(db, limit=5000)))
    data = inventory_overview(_, db)
    codes = [w["code"] for w in data["warehouses"]]
    return _csv("stock", ["sku", "name", *[f"{c}_available" for c in codes], "available", "on_hand", "reserved", "on_order",
                          "demand_7d", "days_of_cover", "status", "unit_cost", "stock_value"],
                ([r["sku"], r["name"], *[r["warehouses"][c]["available"] for c in codes], r["available"], r["on_hand"],
                  r["reserved"], r["on_order"], r["forecast_7d"], r["days_of_cover"] if r["days_of_cover"] is not None else "",
                  r["status"], r["unit_cost"], r["stock_value"]] for r in data["items"]))


@router.post("/inventory/import")
def import_counts(body: ImportIn, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    """Load counted quantities per bin (e.g. a stock-take or an opening list). With `dry_run`
    (the default) nothing changes: you get a preview of every difference first."""
    sites = {w.code: w for w in db.scalars(select(Warehouse))}
    skus = {p.sku.upper(): p for p in db.scalars(select(Product))}
    preview, errors, seen = [], [], set()
    for i, r in enumerate(body.rows, start=2):  # row 1 is the CSV header
        wh, product = sites.get(r.warehouse.strip().upper()), skus.get(r.sku.strip().upper())
        loc = db.scalar(select(Location).where(Location.warehouse_id == wh.id, Location.code == r.location.strip().upper())) if wh else None
        if not wh or not loc or not product:
            what = "site" if not wh else "bin" if not loc else "SKU"
            errors.append({"row": i, "error": f"unknown {what}: {r.warehouse} {r.location} {r.sku}"})
            continue
        if (loc.id, product.id) in seen:
            errors.append({"row": i, "error": f"{r.warehouse} {r.location} {r.sku} appears twice"})
            continue
        seen.add((loc.id, product.id))
        stock = inventory.stock_row(db, loc.id, product.id, create=False)
        current = stock.on_hand if stock else 0
        preview.append({"row": i, "warehouse": wh.code, "location": loc.code, "sku": product.sku, "current": current,
                        "counted": r.counted, "change": r.counted - current, "_loc": loc, "_product": product})
    if not body.dry_run and not errors:
        for item in preview:
            if item["change"]:
                counting.submit_manual(db, item["_loc"], item["_product"], item["counted"], user=user, reason="import",
                                       note="CSV import", source="import")
        audit.record(db, "stock.import", "system", None,
                     f"{user.email} imported counts for {len(preview)} bins ({sum(1 for p in preview if p['change'])} changed)",
                     user=user)
        db.commit()
    else:
        db.rollback()
    for item in preview:
        item.pop("_loc"), item.pop("_product")
    return {"applied": not body.dry_run and not errors, "rows": preview, "errors": errors,
            "changes": sum(1 for p in preview if p["change"]), "net_change": sum(p["change"] for p in preview)}
