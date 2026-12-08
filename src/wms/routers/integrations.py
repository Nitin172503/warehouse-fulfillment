"""One page that shows every built-in integration: the robot fleet, shelf cameras, the forecasting
model, the order-routing and restocking agents, the barcode scanner, email, the database and the
separate simulator. Each card says whether it's working, a few live numbers, and where to use it."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import worker as worker_module
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import (AuditEntry, Forecast, Order, OrderStatus, PickJob, Product, PurchaseOrder, Robot, Role,
                      StockCount, SystemSetting, User, VisionObservation, Warehouse)
from ..schemas import iso
from ..security import require
from ..services import counting, email

router = APIRouter(prefix="/api", tags=["integrations"])

SIMULATOR_URL = "https://nitin172503.github.io/warehouse-fulfillment/"
STALE_AFTER = timedelta(minutes=5)  # a job that hasn't run for this long needs a look


def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def _beat(*jobs: str) -> dict | None:
    """The most recent heartbeat among these worker jobs, or None if none ran in this process."""
    beats = [worker_module.HEARTBEATS[j] for j in jobs if j in worker_module.HEARTBEATS]
    if not beats:
        return None
    latest = max(beats, key=lambda b: b["at"])
    return {"at": iso(latest["at"]), "ok": all(b["ok"] for b in beats), "_at": latest["at"]}


def _status(enabled: bool, beat: dict | None) -> str:
    """on | off | attention | waiting (enabled, but no run seen yet in this process)."""
    if not enabled:
        return "off"
    if not get_settings().run_worker:
        return "on"  # the worker runs in its own process, so there's no heartbeat to check here
    if beat is None:
        return "waiting"
    if not beat["ok"] or utcnow() - beat["_at"] > STALE_AFTER:
        return "attention"
    return "on"


def _actions(db: Session, actor: str, since) -> int:
    return _count(db, AuditEntry, AuditEntry.actor == actor, AuditEntry.created_at >= since)


@router.get("/integrations")
def integrations(_: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    s = get_settings()
    now = utcnow()
    day_ago = now - timedelta(days=1)
    worker_on = s.run_worker
    inv = counting.get_settings(db)
    items: list[dict] = []

    def add(key, name, what, status, stats, link, *, beat=None, toggle=None, note=None, external=False):
        items.append({"key": key, "name": name, "what": what, "status": status, "stats": stats,
                      "link": link, "external": external, "toggle": toggle, "note": note,
                      "last_run": beat["at"] if beat else None})

    # Robot fleet: picks orders on the floor, routed with A* around the shelves.
    robots = dict(db.execute(select(Robot.status, func.count()).group_by(Robot.status)).all())
    beat = _beat("robots")
    add("robots", "Robot fleet", "Robots pick each order, taking the shortest path around the shelves.",
        _status(s.simulate_robots, beat),
        [{"label": "Robots", "value": sum(robots.values())},
         {"label": "Busy now", "value": robots.get("picking", 0)},
         {"label": "Picks in last 24 h", "value": _count(db, PickJob, PickJob.status == "done",
                                                          PickJob.created_at >= day_ago)}],
        "/warehouses", beat=beat,
        note=None if s.simulate_robots else "Simulated robots are off (WMS_SIMULATE_ROBOTS=0); "
                                             "a real fleet manager confirms picks instead.")

    # Shelf cameras: count bins and close counting tasks without anyone walking the aisles.
    beat = _beat("auto_count")
    mismatches = _count(db, VisionObservation, VisionObservation.created_at >= day_ago,
                        VisionObservation.outcome != "match")
    add("cameras", "Shelf cameras", "Cameras count each bin and finish counting tasks as soon as they open.",
        _status(bool(inv["auto_count"]), beat),
        [{"label": "Bins seen in last 24 h", "value": _count(db, VisionObservation, VisionObservation.created_at >= day_ago)},
         {"label": "Differences found", "value": mismatches},
         {"label": "Counts waiting", "value": _count(db, StockCount, StockCount.status == "open")}],
        "/counts", beat=beat, toggle={"setting": "auto_count", "value": bool(inv["auto_count"])})

    # Demand forecasting: a ridge-regression model trained on each product's order history.
    beat = _beat("forecast")
    last_run = db.get(SystemSetting, "forecast_last_run")
    forecast_products = db.scalar(select(func.count(func.distinct(Forecast.product_id)))) or 0
    add("forecasting", "Demand forecasting",
        "Predicts daily demand for every product and suggests what to reorder. Runs once a day.",
        _status(True, beat),
        [{"label": "Products forecast", "value": f"{forecast_products} of {_count(db, Product)}"},
         {"label": "Last run", "value": last_run.value if last_run else "not yet"}],
        "/forecasting", beat=beat)

    # Order-routing agent: picks the best warehouse for each order and reroutes around outages.
    beat = _beat("backorders")
    offline = _count(db, Warehouse, Warehouse.is_online.is_(False))
    add("routing", "Order routing agent",
        "Sends each order to the closest site with stock, splits it when needed, and reroutes when a site goes offline.",
        "attention" if offline and _status(True, beat) == "on" else _status(True, beat),
        [{"label": "Decisions in last 24 h", "value": _actions(db, "agent:fulfillment", day_ago)},
         {"label": "Sites online", "value": f"{_count(db, Warehouse) - offline} of {_count(db, Warehouse)}"},
         {"label": "Backorders", "value": _count(db, Order, Order.status == OrderStatus.backordered.value)}],
        "/orders", beat=beat, note=f"{offline} site(s) offline; orders are going to the others." if offline else None)

    # Restocking agent: turns forecasts into draft purchase orders.
    add("replenishment", "Restocking agent",
        "Drafts purchase orders before stock runs out, using the forecast and each product's service level.",
        _status(True, beat),
        [{"label": "Drafts waiting for approval", "value": _count(db, PurchaseOrder, PurchaseOrder.source == "agent",
                                                                  PurchaseOrder.status == "draft")},
         {"label": "Drafted in last 7 days", "value": _count(db, PurchaseOrder, PurchaseOrder.source == "agent",
                                                             PurchaseOrder.created_at >= now - timedelta(days=7))}],
        "/purchasing", beat=_beat("forecast"))

    # Barcode scanning: phone camera or a USB/Bluetooth scanner, in the browser.
    add("scanner", "Barcode scanner",
        "Scan bin and product labels with a phone camera or any USB or Bluetooth scanner. Nothing to install.",
        "on",
        [{"label": "Products with labels", "value": _count(db, Product)}],
        "/scan")

    # Email: invites, password resets, alerts and the daily summary.
    add("email", "Email", "Sends invites, password resets, sign-up alerts and the daily summary.",
        "on" if email.configured() else "not_set_up",
        [{"label": "Sender", "value": s.email_from or "not set"}],
        "/settings",
        note=None if email.configured() else "Add WMS_EMAIL_API_KEY and WMS_EMAIL_FROM in Render to turn it on.")

    # Database.
    dialect = db.get_bind().dialect.name
    add("database", "Database", "Stores everything: stock, orders, counts and the full history.",
        "on", [{"label": "Engine", "value": "PostgreSQL" if dialect == "postgresql" else dialect.capitalize()}],
        "/reports")

    # The separate simulator: the same robots, cameras, forecasting and agents, run on a whole network.
    add("simulator", "Network simulator",
        "The original what-if simulator. Try outages, demand spikes and fleet sizes without touching real data.",
        "on", [{"label": "Runs in", "value": "your browser"}], SIMULATOR_URL, external=True)

    worker = None if worker_on else "The background worker is off here (WMS_RUN_WORKER=0), so it runs elsewhere."
    return {"items": items, "worker_note": worker, "checked_at": iso(now)}
