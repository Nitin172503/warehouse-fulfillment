"""Stock counts: manual counts, scheduled cycle counts, approvals, and keeping reservations honest.

Rules
- A count that drops a bin below what is already promised to orders frees the missing units
  and sends those orders back to the fulfillment agent (like a short pick does), so robots are
  never sent to pick stock that isn't there.
- A manual count says which number the person saw. If the bin changed meanwhile (a robot picked,
  a delivery arrived), the count is refused with the current number so they can check.
- Any difference needs a reason. Large differences (by units or value) wait for a manager.
- Cycle counts are blind: the counter doesn't see the system number. If their count differs,
  they're asked to count once more before the difference is accepted.
"""

from __future__ import annotations

import itertools
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import emit, utcnow
from ..models import (ROLE_RANK, Allocation, AuditEntry, Location, PickJob, Product, Role, Stock, StockCount, StockLot,
                      SystemSetting, User, VisionObservation, Warehouse)
from . import forecasting, fulfillment, inventory

REASONS = {
    "miscount": "Miscounted before",
    "damaged": "Damaged",
    "lost": "Lost or missing",
    "found": "Found extra",
    "expired": "Expired",
    "other": "Other",
}
SYSTEM_REASONS = {"camera", "short_pick", "import", "approved"}

DEFAULT_SETTINGS = {
    "approval_units": 10,         # differences larger than this many units need a manager
    "approval_value": 500.0,      # ...or worth more than this
    "daily_counts_per_site": 6,   # cycle counts scheduled per site per day
    "stale_count_days": 30,       # bins not counted for this long are flagged
    "auto_count": True,           # shelf cameras count bins the moment they're scheduled (admins can turn it off)
    "expiry_warning_days": 30,    # lots expiring within this many days are flagged
}
CAMERA_ACTOR = "camera:auto"
AUTO_BATCH = None                 # no limit: every open bin is counted in one sweep
SETTINGS_KEY = "inventory_settings"


class CountConflict(Exception):
    """The bin changed between showing the number and submitting the count."""

    def __init__(self, current: int, expected: int):
        super().__init__(f"This bin changed from {expected} to {current} while you were counting.")
        self.current, self.expected = current, expected


# --- settings ------------------------------------------------------------------------------
def get_settings(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    return {**DEFAULT_SETTINGS, **(row.value if row and isinstance(row.value, dict) else {})}


def update_settings(db: Session, changes: dict, user: User) -> dict:
    merged = {**get_settings(db), **{k: v for k, v in changes.items() if k in DEFAULT_SETTINGS and v is not None}}
    row = db.get(SystemSetting, SETTINGS_KEY)
    if row is None:
        db.add(SystemSetting(key=SETTINGS_KEY, value=merged))
    else:
        row.value = merged
    audit.record(db, "settings.inventory", "settings", SETTINGS_KEY,
                 "Inventory rules updated: " + ", ".join(f"{k}={v}" for k, v in changes.items() if v is not None), user=user)
    return merged


# --- keeping reservations honest -------------------------------------------------------------
def protect_reservations(db: Session, stock: Stock, *, actor: str, why: str) -> int:
    """If the bin now holds fewer units than are promised, take the difference back from the
    newest promises and re-plan those orders. Returns the units freed."""
    cut = stock.reserved - stock.on_hand
    if cut <= 0:
        return 0
    allocs = list(db.scalars(
        select(Allocation).join(PickJob, Allocation.pick_job_id == PickJob.id)
        .where(Allocation.location_id == stock.location_id, Allocation.product_id == stock.product_id,
               Allocation.status == "reserved", PickJob.status.in_(fulfillment.OPEN_JOB))
        .order_by(Allocation.id.desc())))
    freed, orders = 0, {}
    for a in allocs:
        if freed >= cut:
            break
        take = min(a.qty, cut - freed)
        a.qty -= take
        freed += take
        if a.qty == 0:
            a.status = "cancelled"
        orders[a.order_id] = a
    stock.reserved = max(0, stock.reserved - freed)
    db.flush()
    loc = stock.location or db.get(Location, stock.location_id)
    product = stock.product or db.get(Product, stock.product_id)
    for order_id in sorted(orders):
        order = fulfillment.load_order(db, order_id)
        for job in order.jobs:
            if job.status == "queued" and not any(x.status == "reserved" for x in job.allocations):
                job.status, job.finished_at = "cancelled", utcnow()
                emit(db, "job", warehouse_id=job.warehouse_id)
        db.flush()
        order.reroute_count += 1
        fulfillment.route_order(db, order, reason=f"{why}: {product.sku} in {loc.code} has fewer units than promised")
        fulfillment.refresh_status(db, order)
    if freed:
        audit.record(db, "stock.reservations_cut", "location", loc.code,
                     f"{loc.code} holds {stock.on_hand} × {product.sku} but {stock.reserved + freed} were promised: "
                     f"{freed} taken back from {len(orders)} order(s) and re-planned",
                     actor=actor, level="warning", orders=sorted(orders))
    return freed


def apply_count(db: Session, stock: Stock, counted: int, *, kind: str, actor: str, user: User | None = None,
                reason: str | None = None, note: str | None = None, reference: str | None = None) -> int:
    """Set a bin to a counted quantity, record it, and fix any promises it breaks."""
    delta = inventory.adjust(db, stock, counted, kind=kind, actor=actor, user=user, note=note, reference=reference,
                             reason=reason)
    loc = stock.location or db.get(Location, stock.location_id)
    loc.last_counted_at = utcnow()
    protect_reservations(db, stock, actor=actor, why="stock count")
    return delta


# --- approval rules --------------------------------------------------------------------------
def needs_approval(db: Session, product: Product, delta: int, user: User | None, *, machine: bool = False) -> bool:
    """Managers and admins apply their own counts. Operators, and machines such as cameras, need a
    manager for large differences, so a faulty sensor can't quietly rewrite stock."""
    if not machine and (user is None or ROLE_RANK[Role(user.role)] >= ROLE_RANK[Role.manager]):
        return False
    rules = get_settings(db)
    return abs(delta) > rules["approval_units"] or abs(delta) * product.unit_cost > rules["approval_value"]


def _check_reason(variance: int, reason: str | None) -> None:
    if variance and not reason:
        raise inventory.StockError("pick a reason for the difference")
    if reason and reason not in REASONS and reason not in SYSTEM_REASONS:
        raise inventory.StockError(f"unknown reason '{reason}'")


def _finish(db: Session, count: StockCount, stock: Stock, counted: int, user: User | None, *,
            reason: str | None, note: str | None, actor: str | None = None) -> str:
    """Record the count against the bin as it is now; apply it or send it for approval."""
    count.expected, count.counted = stock.on_hand, counted
    count.variance = counted - stock.on_hand
    count.reason, count.note = (reason if count.variance else None), note
    count.counted_by_id, count.counted_at = (user.id if user else None), utcnow()
    product, loc = count.product or db.get(Product, count.product_id), count.location or db.get(Location, count.location_id)
    who = actor or audit.actor_of(user)
    if count.variance and needs_approval(db, product, count.variance, user, machine=(actor or "").startswith("camera:")):
        count.status = "awaiting_approval"
        audit.record(db, "count.needs_approval", "location", loc.code,
                     f"{who.split(':', 1)[-1]} counted {counted} × {product.sku} in {loc.code} (system {count.expected}); "
                     f"difference {count.variance:+d} waits for a manager", user=user, level="warning")
        emit(db, "count", warehouse_id=count.warehouse_id)
        return "awaiting_approval"
    count.status = "done"
    apply_count(db, stock, counted, kind="count", actor=who, user=user, reason=count.reason,
                note=note or REASONS.get(count.reason or "", None), reference=f"CNT-{count.id:05d}")
    if count.variance:
        audit.record(db, "stock.count", "location", loc.code,
                     f"{who.split(':', 1)[-1]} counted {product.sku} in {loc.code}: {count.expected} → {counted} "
                     f"({REASONS.get(count.reason, count.reason)})", user=user,
                     level="warning" if abs(count.variance) > get_settings(db)["approval_units"] else "info")
    emit(db, "count", warehouse_id=count.warehouse_id)
    return "applied"


def submit_manual(db: Session, location: Location, product: Product, counted: int, *, user: User,
                  expected: int | None = None, reason: str | None = None, note: str | None = None,
                  source: str = "manual") -> tuple[StockCount, str]:
    """An ad-hoc count of one bin, by someone who could see the system number (`expected`)."""
    if counted < 0:
        raise inventory.StockError("a count can't be negative")
    stock = inventory.stock_row(db, location.id, product.id, lock=True)
    if expected is not None and expected != stock.on_hand:
        raise CountConflict(stock.on_hand, expected)
    _check_reason(counted - stock.on_hand, reason)
    # counting a bin that's on the to-count list finishes that task too
    count = db.scalar(select(StockCount).where(StockCount.location_id == location.id, StockCount.product_id == product.id,
                                               StockCount.status == "open").order_by(StockCount.id).limit(1))
    if count is None:
        count = StockCount(warehouse_id=location.warehouse_id, location_id=location.id, product_id=product.id,
                           source=source, status="open", due_date=utcnow().date())
        db.add(count)
        db.flush()
    return count, _finish(db, count, stock, counted, user, reason=reason, note=note)


def submit_task(db: Session, count: StockCount, counted: int, *, user: User | None, reason: str | None = None,
                note: str | None = None, actor: str | None = None) -> str:
    """A blind count of a scheduled task. Returns recount | applied | awaiting_approval | match."""
    if count.status != "open":
        raise inventory.StockError(f"this count is already {count.status.replace('_', ' ')}")
    if counted < 0:
        raise inventory.StockError("a count can't be negative")
    stock = inventory.stock_row(db, count.location_id, count.product_id, lock=True)
    variance = counted - stock.on_hand
    if variance and count.first_count is None:
        count.first_count = counted  # differs: ask for one more careful count before accepting it
        return "recount"
    _check_reason(variance, reason)
    outcome = _finish(db, count, stock, counted, user, reason=reason, note=note, actor=actor)
    return "match" if not variance else outcome


def approve(db: Session, count: StockCount, user: User, note: str | None = None) -> int:
    """Apply an approved difference to the bin as it is now (stock may have moved since)."""
    if count.status != "awaiting_approval":
        raise inventory.StockError(f"this count is {count.status.replace('_', ' ')}, not awaiting approval")
    stock = inventory.stock_row(db, count.location_id, count.product_id, lock=True)
    target = max(0, stock.on_hand + (count.variance or 0))
    count.status, count.decided_by_id, count.decided_at, count.decision_note = "done", user.id, utcnow(), note
    delta = apply_count(db, stock, target, kind="count", actor=audit.actor_of(user), user=user, reason=count.reason,
                        note=f"approved by {user.email}" + (f": {note}" if note else ""), reference=f"CNT-{count.id:05d}")
    loc, product = count.location, count.product
    audit.record(db, "count.approve", "location", loc.code,
                 f"{user.email} approved the count of {product.sku} in {loc.code}: {count.variance:+d} "
                 f"({REASONS.get(count.reason or '', count.reason)})", user=user)
    emit(db, "count", warehouse_id=count.warehouse_id)
    return delta


def reject(db: Session, count: StockCount, user: User, note: str | None = None) -> StockCount:
    """Discard the count and schedule a recount for today."""
    if count.status != "awaiting_approval":
        raise inventory.StockError(f"this count is {count.status.replace('_', ' ')}, not awaiting approval")
    count.status, count.decided_by_id, count.decided_at, count.decision_note = "rejected", user.id, utcnow(), note
    recount = StockCount(warehouse_id=count.warehouse_id, location_id=count.location_id, product_id=count.product_id,
                         source="recount", status="open", due_date=utcnow().date(),
                         priority_reason="Recount: a manager rejected the last count")
    db.add(recount)
    db.flush()
    auto_count(db)  # cameras recount it straight away when they're on
    audit.record(db, "count.reject", "location", count.location.code,
                 f"{user.email} rejected the count of {count.product.sku} in {count.location.code}; recount scheduled"
                 + (f" ({note})" if note else ""), user=user)
    emit(db, "count", warehouse_id=count.warehouse_id)
    return recount


# --- cycle counting --------------------------------------------------------------------------
def schedule_cycle_counts(db: Session, day: date | None = None, *, per_site: int | None = None) -> int:
    """Pick today's bins to count at each online site. Bins come first when they hold fast movers,
    haven't been counted for a while, or recently disagreed with a camera or a robot."""
    day = day or utcnow().date()
    n = per_site if per_site is not None else int(get_settings(db)["daily_counts_per_site"])
    now = utcnow()
    week_ago = now - timedelta(days=7)
    velocity = {p: forecasting.forecast_for(db, p, 7)[0] for p in db.scalars(select(Product.id))}
    ranked = sorted(velocity, key=lambda p: -velocity[p])
    cls = {p: ("A" if i < len(ranked) * 0.2 else "B" if i < len(ranked) * 0.5 else "C") for i, p in enumerate(ranked)}
    weight = {"A": 3.0, "B": 2.0, "C": 1.0}
    camera_doubt = camera_disagrees(db)
    trouble_codes = {e for (e,) in db.execute(select(AuditEntry.entity_id).where(
        AuditEntry.action.in_(("pick.short", "stock.reservations_cut", "count.reject")), AuditEntry.created_at >= week_ago))}
    open_tasks = {(l, p) for l, p in db.execute(select(StockCount.location_id, StockCount.product_id)
                                                 .where(StockCount.status.in_(("open", "awaiting_approval"))))}
    created = 0
    for wh in db.scalars(select(Warehouse).where(Warehouse.is_online.is_(True)).order_by(Warehouse.code)):
        already = db.scalar(select(func.count()).select_from(StockCount).where(
            StockCount.warehouse_id == wh.id, StockCount.source == "cycle", StockCount.due_date == day)) or 0
        want = n - already
        if want <= 0:
            continue
        scored = []
        for stock, loc in db.execute(select(Stock, Location).join(Location, Stock.location_id == Location.id)
                                     .where(Location.warehouse_id == wh.id, (Stock.on_hand > 0) | (Stock.reserved > 0))):
            if (loc.id, stock.product_id) in open_tasks:
                continue
            age = (now - loc.last_counted_at).days if loc.last_counted_at else 60
            score, why = age * weight[cls.get(stock.product_id, "C")], []
            if (loc.id, stock.product_id) in camera_doubt:
                score, why = score + 100, why + ["a camera saw a different number"]
            if loc.code in trouble_codes or (stock.product and stock.product.sku in trouble_codes):
                score, why = score + 80, why + ["recent short pick or correction"]
            why.append("never counted" if loc.last_counted_at is None else f"last counted {age} d ago")
            if cls.get(stock.product_id) == "A":
                why.append("fast mover")
            scored.append((score, stock.id, loc, stock.product_id, "; ".join(why)))
        for _, _, loc, pid, why in sorted(scored, key=lambda x: (-x[0], x[1]))[:want]:
            db.add(StockCount(warehouse_id=wh.id, location_id=loc.id, product_id=pid, source="cycle", status="open",
                              due_date=day, priority_reason=why[:120].capitalize()))
            created += 1
    if created:
        audit.record(db, "count.schedule", "system", None, f"{created} cycle counts scheduled for {day.isoformat()}",
                     actor="agent:inventory")
        emit(db, "count", warehouse_id=None)
        db.flush()
        auto_count(db)  # with cameras on, the new bins are counted right away: nothing waits in a queue
    return created


def accuracy(db: Session, days: int = 30) -> dict:
    """Share of finished counts where the shelf matched the system."""
    since = utcnow() - timedelta(days=days)
    rows = db.execute(select(StockCount.variance, StockCount.expected).where(
        StockCount.counted_at >= since, StockCount.variance.is_not(None),
        StockCount.status.in_(("done", "awaiting_approval", "rejected")))).all()
    if not rows:
        return {"counts": 0, "exact": 0, "pct": None, "within_2pct": None}
    exact = sum(1 for v, _ in rows if v == 0)
    close = sum(1 for v, e in rows if abs(v) <= max(1, 0.02 * (e or 0)))
    return {"counts": len(rows), "exact": exact, "pct": round(100 * exact / len(rows), 1),
            "within_2pct": round(100 * close / len(rows), 1)}


def alerts(db: Session) -> list[dict]:
    """What the inventory team should look at, most urgent first."""
    out: list[dict] = []
    rules = get_settings(db)
    today = utcnow().date()
    waiting = db.scalar(select(func.count()).select_from(StockCount).where(StockCount.status == "awaiting_approval")) or 0
    if waiting:
        out.append({"level": "warning", "kind": "approvals", "title": f"{waiting} count{'s' if waiting != 1 else ''} awaiting approval",
                    "detail": "Differences above the approval limit don't change stock until a manager approves.",
                    "link": "/counts?tab=approvals"})
    overdue = db.scalar(select(func.count()).select_from(StockCount).where(
        StockCount.status == "open", StockCount.due_date < today)) or 0
    if overdue:
        out.append({"level": "warning", "kind": "overdue", "title": f"{overdue} overdue cycle count{'s' if overdue != 1 else ''}",
                    "detail": "Scheduled on an earlier day and not counted yet.", "link": "/counts"})
    big = list(db.execute(select(StockCount, Location.code, Product.sku).join(Location, StockCount.location_id == Location.id)
                          .join(Product, StockCount.product_id == Product.id)
                          .where(StockCount.counted_at >= utcnow() - timedelta(hours=24), StockCount.variance.is_not(None),
                                 func.abs(StockCount.variance) > rules["approval_units"])
                          .order_by(StockCount.id.desc()).limit(3)))
    for c, code, sku in big:
        out.append({"level": "serious", "kind": "variance", "title": f"Large difference: {sku} in {code}",
                    "detail": f"Counted {c.counted}, system had {c.expected} ({c.variance:+d}).", "link": f"/inventory/{c.product_id}"})
    from .lots import today as lot_today
    expired = db.execute(select(func.count(), func.coalesce(func.sum(StockLot.qty), 0)).where(
        StockLot.qty > 0, StockLot.expiry_date < lot_today())).one()
    if expired[0]:
        out.insert(0, {"level": "serious", "kind": "expired", "title": f"{expired[1]} expired unit{'s' if expired[1] != 1 else ''} on the shelf",
                       "detail": f"{expired[0]} lot{'s' if expired[0] != 1 else ''} past their expiry date. They won't be sent to "
                                 "customers; write them off once they're removed.", "link": "/expiry?status=expired"})
    warn = int(rules["expiry_warning_days"])
    soon = db.execute(select(func.count(), func.coalesce(func.sum(StockLot.qty), 0)).where(
        StockLot.qty > 0, StockLot.expiry_date >= lot_today(), StockLot.expiry_date <= lot_today() + timedelta(days=warn))).one()
    if soon[0]:
        out.append({"level": "warning", "kind": "expiring", "title": f"{soon[1]} unit{'s' if soon[1] != 1 else ''} expire within {warn} days",
                    "detail": f"{soon[0]} lot{'s' if soon[0] != 1 else ''}. Orders already take the oldest stock first.",
                    "link": "/expiry?status=soon"})
    stale_before = utcnow() - timedelta(days=int(rules["stale_count_days"]))
    stale = db.scalar(select(func.count(func.distinct(Location.id))).select_from(Stock).join(Location, Stock.location_id == Location.id)
                      .where(Stock.on_hand > 0, (Location.last_counted_at.is_(None)) | (Location.last_counted_at < stale_before))) or 0
    if stale:
        out.append({"level": "info", "kind": "stale", "title": f"{stale} bin{'s' if stale != 1 else ''} not counted in {rules['stale_count_days']} days",
                    "detail": "Cycle counting works through these, fast movers first.", "link": "/counts"})
    full = list(db.execute(select(Location, func.sum(Stock.on_hand)).join(Stock, Stock.location_id == Location.id)
                           .where(Location.capacity.is_not(None)).group_by(Location.id)
                           .having(func.sum(Stock.on_hand) >= Location.capacity * 0.95)))
    if full:
        out.append({"level": "info", "kind": "full", "title": f"{len(full)} bin{'s' if len(full) != 1 else ''} 95% full or more",
                    "detail": ", ".join(l.code for l, _ in full[:6]) + ("…" if len(full) > 6 else ""), "link": "/inventory?tab=bins"})
    return out


# --- automatic counting by shelf cameras --------------------------------------------------------
def camera_reading(stock: Stock) -> int:
    """What a shelf camera sees in this bin. Simulated here (the shelf matches the system); a real
    deployment posts readings to /api/vision/observations instead, which closes tasks the same way."""
    return stock.on_hand


def auto_count(db: Session, limit: int | None = AUTO_BATCH) -> int:
    """Let the shelf cameras count open tasks, overdue first. Matches finish the task; small
    differences correct stock; large ones wait for a manager. Returns bins counted."""
    if not get_settings(db)["auto_count"]:
        return 0
    q = select(StockCount).where(StockCount.status == "open").order_by(StockCount.due_date, StockCount.id)
    tasks = list(db.scalars(q.limit(limit) if limit else q))
    for task in tasks:
        stock = inventory.stock_row(db, task.location_id, task.product_id, lock=True)
        seen = camera_reading(stock)
        db.add(VisionObservation(location_id=task.location_id, product_id=task.product_id, camera="auto-sweep",
                                 counted=seen, confidence=0.97, system_count=stock.on_hand,
                                 outcome="match" if seen == stock.on_hand else "adjusted"))
        _finish(db, task, stock, seen, None, reason="camera" if seen != stock.on_hand else None,
                note="Counted by shelf camera", actor=CAMERA_ACTOR)
    if tasks:
        emit(db, "count", warehouse_id=None)
    return len(tasks)


def close_task_from_camera(db: Session, location_id: int, product_id: int, *, system_before: int, counted: int,
                           camera: str) -> None:
    """A confident camera reading (match or confirmed correction) also completes that bin's open task."""
    task = db.scalar(select(StockCount).where(StockCount.location_id == location_id, StockCount.product_id == product_id,
                                              StockCount.status == "open").order_by(StockCount.id).limit(1))
    if task is None:
        return
    task.expected, task.counted, task.variance = system_before, counted, counted - system_before
    task.reason = "camera" if task.variance else None
    task.note = f"Counted by camera {camera}"
    task.status, task.counted_at = "done", utcnow()
    emit(db, "count", warehouse_id=task.warehouse_id)


def camera_disagrees(db: Session, pairs: set[tuple[int, int]] | None = None) -> set[tuple[int, int]]:
    """(location, product) pairs whose LATEST confident camera reading still disagrees with stock
    (outcome "pending"). A later match or confirmed correction clears it."""
    latest = (select(VisionObservation.location_id, VisionObservation.product_id,
                     func.max(VisionObservation.id).label("last_id"))
              .where(VisionObservation.outcome != "low_confidence")
              .group_by(VisionObservation.location_id, VisionObservation.product_id).subquery())
    q = (select(VisionObservation.location_id, VisionObservation.product_id)
         .join(latest, VisionObservation.id == latest.c.last_id).where(VisionObservation.outcome == "pending"))
    if pairs is not None:
        if not pairs:
            return set()
        q = q.where(VisionObservation.location_id.in_({l for l, _ in pairs}))
    found = {(l, p) for l, p in db.execute(q)}
    return found & pairs if pairs is not None else found


# --- whole-aisle counts ----------------------------------------------------------------------
def aisle_of(code: str) -> str:
    """Bin codes are <aisle letter><side>-<position>, e.g. D1-06 is aisle D."""
    letters = "".join(itertools.takewhile(str.isalpha, code))
    return letters or code.split("-")[0]


def aisles(db: Session, warehouse: Warehouse) -> list[dict]:
    """Each aisle of a site: bins, product slots to count, the oldest count, and open tasks."""
    now = utcnow()
    open_pairs = {(l, p) for l, p in db.execute(select(StockCount.location_id, StockCount.product_id).where(
        StockCount.warehouse_id == warehouse.id, StockCount.status.in_(("open", "awaiting_approval"))))}
    out: dict[str, dict] = {}
    for loc in db.scalars(select(Location).where(Location.warehouse_id == warehouse.id).order_by(Location.code)):
        a = out.setdefault(aisle_of(loc.code), {"aisle": aisle_of(loc.code), "bins": 0, "slots": 0, "units": 0,
                                                "open": 0, "oldest_days": None, "never_counted": 0})
        a["bins"] += 1
        if loc.last_counted_at is None:
            a["never_counted"] += 1
        else:
            age = (now - loc.last_counted_at).days
            a["oldest_days"] = max(a["oldest_days"] or 0, age)
    for stock, loc in db.execute(select(Stock, Location).join(Location, Stock.location_id == Location.id).where(
            Location.warehouse_id == warehouse.id, (Stock.on_hand > 0) | (Stock.reserved > 0))):
        a = out[aisle_of(loc.code)]
        a["slots"] += 1
        a["units"] += stock.on_hand
        a["open"] += (loc.id, stock.product_id) in open_pairs
    return list(out.values())


def schedule_aisles(db: Session, warehouse: Warehouse, wanted: list[str], *, user: User | None) -> dict:
    """Add every stocked bin in the chosen aisles to today's count list (wall-to-wall count of an area).
    Bins already waiting to be counted aren't added twice."""
    wanted = sorted({a.strip().upper() for a in wanted if a.strip()})
    known = {a["aisle"] for a in aisles(db, warehouse)}
    unknown = [a for a in wanted if a not in known]
    if unknown or not wanted:
        raise inventory.StockError(f"{warehouse.code} has no aisle {', '.join(unknown)}" if unknown else "choose at least one aisle")
    open_pairs = {(l, p) for l, p in db.execute(select(StockCount.location_id, StockCount.product_id).where(
        StockCount.status.in_(("open", "awaiting_approval"))))}
    who = user.name if user else "the system"
    created, skipped, today = 0, 0, utcnow().date()
    for stock, loc in db.execute(select(Stock, Location).join(Location, Stock.location_id == Location.id).where(
            Location.warehouse_id == warehouse.id, (Stock.on_hand > 0) | (Stock.reserved > 0))
            .order_by(Location.code, Stock.product_id)):
        if aisle_of(loc.code) not in wanted:
            continue
        if (loc.id, stock.product_id) in open_pairs:
            skipped += 1
            continue
        db.add(StockCount(warehouse_id=warehouse.id, location_id=loc.id, product_id=stock.product_id, source="aisle",
                          status="open", due_date=today,
                          priority_reason=f"Aisle {aisle_of(loc.code)} count requested by {who}"[:120]))
        created += 1
    label = ", ".join(wanted)
    audit.record(db, "count.aisle", "warehouse", warehouse.code,
                 f"{created} bins in {warehouse.code} aisle{'s' if len(wanted) > 1 else ''} {label} added to today's counts"
                 + (f" ({skipped} were already waiting)" if skipped else ""), user=user, actor=None if user else "system",
                 aisles=wanted, created=created, skipped=skipped)
    db.flush()
    counted = auto_count(db) if created else 0  # cameras count them straight away when they're on
    emit(db, "count", warehouse_id=warehouse.id)
    return {"created": created, "already_open": skipped, "aisles": wanted, "counted_by_camera": counted}
