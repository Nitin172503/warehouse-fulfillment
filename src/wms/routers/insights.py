"""Dashboard KPIs and the activity (audit) log."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db, utcnow
from ..guest import ACTIVITY_ENTITIES
from ..models import AuditEntry, Location, Order, PickJob, Product, PurchaseOrder, Robot, Stock, StockCount, User, Warehouse
from ..schemas import audit_out
from ..security import current_user
from ..services import counting, forecasting


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"

router = APIRouter(prefix="/api", tags=["dashboard & activity"])


def _hourly(db: Session, now, hours: int) -> list[dict]:
    """Orders received and shipped per hour for the last `hours` hours (oldest first)."""
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)
    buckets = [{"t": (start + timedelta(hours=i)).isoformat() + "Z", "received": 0, "shipped": 0} for i in range(hours)]
    for (c,) in db.execute(select(Order.created_at).where(Order.created_at >= start)):
        i = int((c - start).total_seconds() // 3600)
        if 0 <= i < hours:
            buckets[i]["received"] += 1
    for (s_,) in db.execute(select(Order.shipped_at).where(Order.shipped_at.is_not(None), Order.shipped_at >= start)):
        i = int((s_ - start).total_seconds() // 3600)
        if 0 <= i < hours:
            buckets[i]["shipped"] += 1
    return buckets


@router.get("/dashboard")
def dashboard(range_: str = Query(default="auto", alias="range", pattern="^(auto|24h|7d|14d|30d)$"),
              me: User = Depends(current_user), db: Session = Depends(get_db)):
    now = utcnow()
    day_ago = now - timedelta(days=1)
    count = lambda *where: db.scalar(select(func.count()).select_from(Order).where(*where)) or 0  # noqa: E731
    status_counts = dict(db.execute(select(Order.status, func.count()).group_by(Order.status)).all())
    shipped_24h = list(db.execute(select(Order.created_at, Order.shipped_at)
                                  .where(Order.shipped_at.is_not(None), Order.shipped_at >= day_ago)).all())
    # time to ship: orders placed AND shipped in the last 24 h, so a few old ones (e.g. left over
    # while the server slept) don't distort it; the median is the "typical" order
    cycle = sorted((s - c).total_seconds() for c, s in shipped_24h if c >= day_ago)
    trends = _hourly(db, now, 24)
    prev = {"orders": count(Order.created_at >= now - timedelta(days=2), Order.created_at < day_ago),
            "shipped": db.scalar(select(func.count()).select_from(Order).where(
                Order.shipped_at >= now - timedelta(days=2), Order.shipped_at < day_ago)) or 0}
    if range_ == "auto":
        has_history = db.scalar(select(func.count()).select_from(Order).where(Order.created_at < now - timedelta(days=2))) or 0
        range_ = "14d" if has_history else "24h"
    if range_ == "24h":
        series = [{"t": p["t"], "received": p["received"], "shipped": p["shipped"]} for p in trends]
    else:
        n = int(range_[:-1])
        start = (now - timedelta(days=n - 1)).date()
        rec = dict(db.execute(select(func.date(Order.created_at), func.count()).where(func.date(Order.created_at) >= start)
                              .group_by(func.date(Order.created_at))).all())
        shp = dict(db.execute(select(func.date(Order.shipped_at), func.count()).where(
            Order.shipped_at.is_not(None), func.date(Order.shipped_at) >= start).group_by(func.date(Order.shipped_at))).all())
        days_ = [start + timedelta(days=i) for i in range(n)]
        get = lambda d, t: t.get(d, t.get(d.isoformat(), 0))  # noqa: E731 - sqlite returns strings
        series = [{"t": d.isoformat(), "received": get(d, rec), "shipped": get(d, shp)} for d in days_]
    robots = list(db.scalars(select(Robot)))
    stock_value = db.scalar(select(func.coalesce(func.sum(Stock.on_hand * Product.unit_cost), 0))
                            .join(Product, Stock.product_id == Product.id)) or 0

    # orders received vs shipped per day, last 14 days
    since = (now - timedelta(days=13)).date()
    received = dict(db.execute(select(func.date(Order.created_at), func.count()).where(func.date(Order.created_at) >= since)
                               .group_by(func.date(Order.created_at))).all())
    shipped = dict(db.execute(select(func.date(Order.shipped_at), func.count()).where(Order.shipped_at.is_not(None),
                                                                                     func.date(Order.shipped_at) >= since)
                              .group_by(func.date(Order.shipped_at))).all())
    days = [since + timedelta(days=i) for i in range(14)]
    key = lambda d, table: table.get(d, table.get(d.isoformat(), 0))  # noqa: E731 - sqlite returns strings

    accuracy = counting.accuracy(db)
    suggestions = forecasting.suggestions(db)
    low = sorted({s["sku"] for s in suggestions if s["suggested_qty"] > 0})
    attention = []
    for w in db.scalars(select(Warehouse).where(Warehouse.is_online.is_(False))):
        attention.append({"level": "critical", "title": f"{w.code} is offline", "detail": "New orders ship from the other sites.",
                          "link": "/warehouses"})
    if status_counts.get("backordered"):
        attention.append({"level": "warning", "title": f"{plural(status_counts['backordered'], 'order')} backordered",
                          "detail": "They ship automatically when stock arrives.", "link": "/orders?status=backordered"})
    drafts = db.scalar(select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.status == "draft")) or 0
    if drafts:
        attention.append({"level": "info", "title": f"{plural(drafts, 'purchase order')} awaiting approval",
                          "detail": "Drafted by the replenishment agent or your team.", "link": "/purchasing?status=draft"})
    if low:
        attention.append({"level": "warning", "title": f"{plural(len(low), 'product')} below reorder point",
                          "detail": ", ".join(low[:6]) + ("…" if len(low) > 6 else ""), "link": "/inventory?filter=low"})
    people_waiting = 0
    if me.role == "admin":
        pending = db.scalar(select(func.count()).select_from(User).where(User.approved.is_(False))) or 0
        resets = db.scalar(select(func.count()).select_from(User).where(User.reset_requested_at.is_not(None))) or 0
        people_waiting = pending + resets
        if pending:
            attention.append({"level": "info", "title": f"{plural(pending, 'account request')} to review",
                              "detail": "People asked for an account on the sign-up page.", "link": "/users"})
        if resets:
            attention.append({"level": "info", "title": f"{plural(resets, 'password reset')} requested",
                              "detail": "Create a reset link on the Users page and send it to them.", "link": "/users"})
    for a in counting.alerts(db):
        if a["kind"] in ("approvals", "overdue", "variance"):
            attention.append({k: a[k] for k in ("level", "title", "detail", "link")})
    for e in db.scalars(select(AuditEntry).where(AuditEntry.action == "pick.short", AuditEntry.created_at >= now - timedelta(hours=2))
                        .order_by(AuditEntry.id.desc()).limit(3)):
        attention.append({"level": "serious", "title": "Short pick", "detail": e.summary, "link": f"/orders?q={e.entity_id}"})

    return {
        "kpis": {
            "orders_24h": count(Order.created_at >= day_ago),
            "shipped_24h": len(shipped_24h),
            "open_orders": sum(status_counts.get(s, 0) for s in ("allocated", "picking", "picked", "backordered")),
            "ready_to_ship": status_counts.get("picked", 0),
            "backordered": status_counts.get("backordered", 0),
            "avg_cycle_s": round(sum(cycle) / len(cycle)) if cycle else None,
            "median_cycle_s": round(cycle[len(cycle) // 2]) if cycle else None,
            "p95_cycle_s": round(cycle[int(0.95 * (len(cycle) - 1))]) if cycle else None,
            "orders_prev_24h": prev["orders"],
            "shipped_prev_24h": prev["shipped"],
            "robots_busy": sum(r.status == "picking" for r in robots),
            "robots_total": len(robots),
            "queued_jobs": db.scalar(select(func.count()).select_from(PickJob).where(PickJob.status == "queued")) or 0,
            "stock_value": round(float(stock_value), 2),
            "low_stock": len(low),
            "drafts": drafts,
            "inventory_accuracy": accuracy["pct"],
            "counts_30d": accuracy["counts"],
            "people_waiting": people_waiting,
            "counts_open": db.scalar(select(func.count()).select_from(StockCount).where(StockCount.status == "open")) or 0,
        },
        "orders_per_day": [{"day": d.isoformat(), "received": key(d, received), "shipped": key(d, shipped)} for d in days],
        "series": {"range": range_, "points": series},
        "trends": {"orders": [p["received"] for p in trends], "shipped": [p["shipped"] for p in trends]},
        "attention": attention,
    }


@router.get("/activity")
def activity(
    limit: int = Query(default=100, ge=1, le=500),
    before_id: int | None = None,
    level: str | None = None,
    kind: str | None = Query(default=None, pattern="^(agents|people|exceptions)$"),
    q: str | None = Query(default=None, max_length=80),
    me: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(AuditEntry)
    if me.is_guest:
        query = query.where(AuditEntry.entity.in_(ACTIVITY_ENTITIES))
    if before_id:
        query = query.where(AuditEntry.id < before_id)
    if level:
        query = query.where(AuditEntry.level.in_(level.split(",")))
    if kind == "agents":
        query = query.where(or_(AuditEntry.actor.like("agent:%"), AuditEntry.actor.like("robot:%"),
                                AuditEntry.actor.like("camera:%")))
    elif kind == "people":
        query = query.where(AuditEntry.actor.like("user:%"))
    elif kind == "exceptions":
        query = query.where(AuditEntry.level.in_(("warning", "critical")))
    if q:
        like = f"%{q}%"
        query = query.where(or_(AuditEntry.entity_id.ilike(like), *([] if me.is_guest else [AuditEntry.summary.ilike(like)])))
    return [audit_out(a) for a in db.scalars(query.order_by(AuditEntry.id.desc()).limit(limit))]
