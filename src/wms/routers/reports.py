"""Reports: stock value over time, orders and shipping speed per site, inventory accuracy trend,
top products. JSON for the page, CSV for spreadsheets (the page prints to PDF)."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import timedelta
from statistics import median

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db, utcnow
from ..models import Allocation, Order, OrderLine, Product, Stock, StockCount, StockMovement, User, Warehouse
from ..security import current_user
from ..services import shrink

router = APIRouter(prefix="/api", tags=["reports"])


def build_report(db: Session, days: int) -> dict:
    now = utcnow()
    today = now.date()
    since = now - timedelta(days=days)
    day_list = [today - timedelta(days=days - 1 - i) for i in range(days)]
    products = {p.id: p for p in db.scalars(select(Product))}

    # stock value per day: today's value, walked backwards through the ledger
    value_now = float(db.scalar(select(func.coalesce(func.sum(Stock.on_hand * Product.unit_cost), 0))
                                .join(Product, Stock.product_id == Product.id)) or 0)
    delta_by_day: dict = defaultdict(float)
    for created, pid, delta in db.execute(select(StockMovement.created_at, StockMovement.product_id, StockMovement.delta)
                                          .where(StockMovement.created_at >= since)):
        delta_by_day[created.date()] += delta * (products[pid].unit_cost if pid in products else 0)
    stock_value, level = [], value_now
    for d in reversed(day_list):
        stock_value.append({"day": d.isoformat(), "value": round(level, 2)})
        level -= delta_by_day.get(d, 0)
    stock_value.reverse()

    # orders and shipping speed per site (an order belongs to the site that shipped most of it)
    sites = {w.id: w.code for w in db.scalars(select(Warehouse).order_by(Warehouse.code))}
    order_site: dict[int, int] = {}
    for oid, wid, qty in db.execute(select(Allocation.order_id, Allocation.warehouse_id, func.sum(Allocation.picked_qty + Allocation.qty))
                                    .join(Order, Allocation.order_id == Order.id).where(Order.created_at >= since)
                                    .group_by(Allocation.order_id, Allocation.warehouse_id)
                                    .order_by(Allocation.order_id, func.sum(Allocation.picked_qty + Allocation.qty))):
        order_site[oid] = wid  # last (largest) wins
    per_site = {wid: {"orders": 0, "shipped": 0, "cycle": []} for wid in sites}
    for o in db.scalars(select(Order).where(Order.created_at >= since, Order.status != "cancelled")):
        wid = order_site.get(o.id)
        if wid not in per_site:
            continue
        per_site[wid]["orders"] += 1
        if o.shipped_at:
            per_site[wid]["shipped"] += 1
            per_site[wid]["cycle"].append((o.shipped_at - o.created_at).total_seconds())
    sites_out = [{"warehouse": sites[w], "orders": v["orders"], "shipped": v["shipped"],
                  "median_ship_s": round(median(v["cycle"])) if v["cycle"] else None,
                  "p95_ship_s": round(sorted(v["cycle"])[int(0.95 * (len(v["cycle"]) - 1))]) if v["cycle"] else None}
                 for w, v in per_site.items()]

    # inventory accuracy per day
    acc: dict = defaultdict(lambda: [0, 0])
    for counted_at, variance in db.execute(select(StockCount.counted_at, StockCount.variance)
                                           .where(StockCount.counted_at >= since, StockCount.variance.is_not(None))):
        a = acc[counted_at.date()]
        a[0] += 1
        a[1] += variance == 0
    accuracy = [{"day": d.isoformat(), "counts": acc[d][0], "pct": round(100 * acc[d][1] / acc[d][0], 1) if acc[d][0] else None}
                for d in day_list]

    # top products by units ordered
    top = db.execute(select(OrderLine.product_id, func.sum(OrderLine.qty).label("units"), func.count(func.distinct(OrderLine.order_id)))
                     .join(Order, OrderLine.order_id == Order.id)
                     .where(Order.created_at >= since, Order.status != "cancelled")
                     .group_by(OrderLine.product_id).order_by(func.sum(OrderLine.qty).desc()).limit(10)).all()
    top_out = [{"sku": products[p].sku, "name": products[p].name, "units": int(u), "orders": int(n),
                "value": round(int(u) * products[p].unit_cost, 2)} for p, u, n in top if p in products]

    total_counts = sum(a[0] for a in acc.values())
    all_cycles = [c for v in per_site.values() for c in v["cycle"]]
    return {
        "days": days, "generated_at": now.isoformat() + "Z",
        "summary": {
            "stock_value": round(value_now, 2),
            "stock_value_change": round(value_now - stock_value[0]["value"], 2) if stock_value else 0,
            "orders": sum(v["orders"] for v in per_site.values()),
            "shipped": sum(v["shipped"] for v in per_site.values()),
            "median_ship_s": round(median(all_cycles)) if all_cycles else None,
            "accuracy_pct": round(100 * sum(a[1] for a in acc.values()) / total_counts, 1) if total_counts else None,
            "counts": total_counts,
        },
        "stock_value": stock_value, "sites": sites_out, "accuracy": accuracy, "top_products": top_out,
    }


@router.get("/reports")
def reports(days: int = Query(default=30, ge=7, le=180), _: User = Depends(current_user), db: Session = Depends(get_db)):
    return build_report(db, days)


@router.get("/reports/export")
def export(days: int = Query(default=30, ge=7, le=180), what: str = Query(default="summary", pattern="^(stock_value|sites|accuracy|top_products|summary)$"),
           _: User = Depends(current_user), db: Session = Depends(get_db)):
    r = build_report(db, days)
    buf = io.StringIO()
    w = csv.writer(buf)
    if what == "stock_value":
        w.writerow(["day", "stock_value"]); w.writerows([[x["day"], x["value"]] for x in r["stock_value"]])  # noqa: E702
    elif what == "sites":
        w.writerow(["warehouse", "orders", "shipped", "median_ship_seconds", "p95_ship_seconds"])
        w.writerows([[s["warehouse"], s["orders"], s["shipped"], s["median_ship_s"] or "", s["p95_ship_s"] or ""] for s in r["sites"]])
    elif what == "accuracy":
        w.writerow(["day", "counts", "accuracy_pct"]); w.writerows([[x["day"], x["counts"], x["pct"] if x["pct"] is not None else ""] for x in r["accuracy"]])  # noqa: E702
    elif what == "top_products":
        w.writerow(["sku", "name", "units", "orders", "value_at_cost"]); w.writerows([[t["sku"], t["name"], t["units"], t["orders"], t["value"]] for t in r["top_products"]])  # noqa: E702
    else:
        w.writerow(["metric", "value"]); w.writerows([[k, v if v is not None else ""] for k, v in r["summary"].items()])  # noqa: E702
    stamp = utcnow().strftime("%Y%m%d")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="report-{what}-{days}d-{stamp}.csv"'})


# --- shrink ----------------------------------------------------------------------------------
@router.get("/reports/shrink")
def shrink_report(days: int = Query(default=30, ge=7, le=365), warehouse_id: int | None = None,
                  _: User = Depends(current_user), db: Session = Depends(get_db)):
    return shrink.build(db, days, warehouse_id)


@router.get("/reports/shrink/export")
def shrink_export(days: int = Query(default=30, ge=7, le=365), warehouse_id: int | None = None,
                  what: str = Query(default="reasons", pattern="^(reasons|sites|products|losses|trend)$"),
                  _: User = Depends(current_user), db: Session = Depends(get_db)):
    r = shrink.build(db, days, warehouse_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["lost_units", "lost_value", "found_units", "found_value", "net_units", "net_value", "corrections"]
    if what == "reasons":
        w.writerow(["reason", *cols]); w.writerows([[x["label"], *(x[c] for c in cols)] for x in r["by_reason"]])  # noqa: E702
    elif what == "sites":
        w.writerow(["warehouse", *cols]); w.writerows([[x["warehouse"], *(x[c] for c in cols)] for x in r["by_site"]])  # noqa: E702
    elif what == "products":
        w.writerow(["sku", "name", "main_reason", *cols])
        w.writerows([[x["sku"], x["name"], x["main_reason"], *(x[c] for c in cols)] for x in r["products"]])
    elif what == "trend":
        w.writerow(["day", "lost_value", "found_value"]); w.writerows([[x["day"], x["lost_value"], x["found_value"]] for x in r["trend"]])  # noqa: E702
    else:
        keys = ["at", "sku", "name", "warehouse", "location", "units", "value", "reason", "kind", "reference", "actor"]
        w.writerow(keys); w.writerows([[x[k] if x[k] is not None else "" for k in keys] for x in r["largest_losses"]])  # noqa: E702
    stamp = utcnow().strftime("%Y%m%d")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="shrink-{what}-{days}d-{stamp}.csv"'})
