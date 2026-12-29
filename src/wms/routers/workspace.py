"""Per-person home ("what needs me"), the admin setup checklist, global search, and notifications."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, utcnow
from ..models import ROLE_RANK, AuditEntry, Location, Order, Product, PurchaseOrder, Role, StockCount, SystemSetting, User, Warehouse
from ..roles import DEFAULT_LABELS, role_labels
from ..schemas import audit_out, iso
from ..security import current_user
from ..services import counting
from ..services.seed import DEMO_USERS

router = APIRouter(prefix="/api", tags=["workspace"])


def _rank(user: User) -> int:
    return ROLE_RANK[Role(user.role)]


def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@router.get("/home")
def home(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The tasks waiting for this person, by role, most urgent first. Each task carries a short
    preview of the next items, how long the oldest has waited, progress where it makes sense,
    and an optional one-tap action."""
    now = utcnow()
    today = now.date()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = _rank(user)
    tasks: list[dict] = []

    def add(kind: str, n: int, title: str, detail: str, link: str, level: str = "info", *, preview=(), oldest=None,
            progress=None, action=None) -> None:
        if n:
            tasks.append({"kind": kind, "count": n, "title": title, "detail": detail, "link": link, "level": level,
                          "preview": list(preview)[:3], "oldest_at": iso(oldest), "progress": progress, "action": action})

    if r >= ROLE_RANK[Role.operator]:
        open_counts = list(db.execute(
            select(StockCount, Location.code, Warehouse.code, Product.sku, Product.name)
            .join(Location, StockCount.location_id == Location.id).join(Warehouse, StockCount.warehouse_id == Warehouse.id)
            .join(Product, StockCount.product_id == Product.id)
            .where(StockCount.status == "open").order_by(StockCount.due_date, StockCount.id)))
        overdue = sum(1 for c, *_ in open_counts if c.due_date and c.due_date < today)
        done_today = _count(db, StockCount, StockCount.counted_at >= midnight)
        cameras_count = counting.get_settings(db)["auto_count"]
        add("count", 0 if cameras_count else len(open_counts), "Bins to count", f"{overdue} overdue" if overdue else "Today's cycle counts", "/counts",
            "warning" if overdue else "info",
            preview=[{"label": f"{wc} · {lc}", "sub": f"{name} ({sku})", "link": "/counts"} for c, lc, wc, sku, name in open_counts],
            oldest=min((c.created_at for c, *_ in open_counts), default=None),
            progress={"done": done_today, "total": done_today + len(open_counts), "label": "counted today"},
            action={"label": "Start counting", "link": "/scan"})
        ready = list(db.scalars(select(Order).where(Order.status == "picked").order_by(Order.picked_at, Order.id)))
        add("ship", len(ready), "Orders ready to ship", "Picked and waiting at the dock", "/orders?status=picked",
            "warning" if any(o.picked_at and (now - o.picked_at).total_seconds() > 4 * 3600 for o in ready) else "info",
            preview=[{"label": o.number, "sub": o.customer, "link": f"/orders?id={o.id}"} for o in ready],
            oldest=min((o.picked_at for o in ready if o.picked_at), default=None),
            action={"label": f"Ship all {len(ready)}", "post": "/api/orders/ship-ready", "confirm": f"Mark all {len(ready)} picked orders as shipped?"})
        incoming = list(db.scalars(select(PurchaseOrder).where(PurchaseOrder.status == "ordered").order_by(PurchaseOrder.ordered_at)))
        codes = dict(db.execute(select(Warehouse.id, Warehouse.code)).all())
        add("receive", len(incoming), "Deliveries to receive", "Purchase orders sent to suppliers", "/purchasing?status=ordered",
            preview=[{"label": po.number, "sub": f"{codes.get(po.warehouse_id, '')} · {po.supplier}", "link": "/purchasing?status=ordered"} for po in incoming],
            oldest=min((po.ordered_at for po in incoming if po.ordered_at), default=None),
            action={"label": "Receive", "link": "/scan?mode=receive"})
        back = list(db.scalars(select(Order).where(Order.status == "backordered").order_by(Order.created_at)))
        add("backorder", len(back), "Backordered orders", "They ship automatically when stock arrives", "/orders?status=backordered",
            "warning", preview=[{"label": o.number, "sub": o.customer, "link": f"/orders?id={o.id}"} for o in back],
            oldest=min((o.created_at for o in back), default=None))
    if r >= ROLE_RANK[Role.manager]:
        waiting = list(db.execute(select(StockCount, Location.code, Product.sku).join(Location, StockCount.location_id == Location.id)
                                  .join(Product, StockCount.product_id == Product.id)
                                  .where(StockCount.status == "awaiting_approval").order_by(StockCount.counted_at)))
        add("approve_count", len(waiting), "Counts to approve", "Large differences found by your team", "/counts?tab=approvals",
            "warning", preview=[{"label": f"{sku} · {lc}", "sub": f"{c.variance:+d} units", "link": "/counts?tab=approvals"}
                                for c, lc, sku in waiting],
            oldest=min((c.counted_at for c, *_ in waiting if c.counted_at), default=None),
            action={"label": "Review", "link": "/counts?tab=approvals"})
        drafts = list(db.scalars(select(PurchaseOrder).where(PurchaseOrder.status == "draft").order_by(PurchaseOrder.created_at)))
        add("approve_po", len(drafts), "Purchase orders to approve", "Drafted by the replenishment agent or your team",
            "/purchasing?status=draft", preview=[{"label": po.number, "sub": f"{po.source} · {sum(l.qty for l in po.lines):,} units",
                                                   "link": "/purchasing?status=draft"} for po in drafts],
            oldest=min((po.created_at for po in drafts), default=None), action={"label": "Review", "link": "/purchasing?status=draft"})
        offline = list(db.scalars(select(Warehouse).where(Warehouse.is_online.is_(False))))
        add("offline", len(offline), "Sites offline", "Orders ship from the other sites", "/warehouses", "critical",
            preview=[{"label": w.code, "sub": w.name, "link": f"/warehouses/{w.id}"} for w in offline])
    if r >= ROLE_RANK[Role.admin]:
        pending = list(db.scalars(select(User).where(User.approved.is_(False)).order_by(User.created_at)))
        add("people", len(pending), "Account requests", "People asking to join", "/users",
            preview=[{"label": u.name, "sub": u.email, "link": "/users"} for u in pending],
            oldest=min((u.created_at for u in pending), default=None), action={"label": "Review", "link": "/users"})
        resets = list(db.scalars(select(User).where(User.reset_requested_at.is_not(None))))
        add("reset", len(resets), "Password resets", "Send them a reset link", "/users",
            preview=[{"label": u.name, "sub": u.email, "link": "/users"} for u in resets],
            oldest=min((u.reset_requested_at for u in resets), default=None))
    order = {"critical": 0, "warning": 1, "info": 2}
    tasks.sort(key=lambda t: order[t["level"]])
    return {"role": user.role, "tasks": tasks, "setup": setup_checklist(db, user) if r >= ROLE_RANK[Role.admin] else None}


def setup_checklist(db: Session, user: User) -> dict:
    """First steps for a new deployment. Each item checks the real state, so it ticks itself."""
    demo_emails = {e for e, _, _ in DEMO_USERS}
    real_people = _count(db, User, User.email.not_in(demo_emails | {user.email}))
    renamed = role_labels(db) != DEFAULT_LABELS
    rules_saved = db.get(SystemSetting, "inventory_settings") is not None
    counted = _count(db, StockCount, StockCount.counted_by_id == user.id) > 0
    items = [
        {"key": "password", "title": "Change your password", "done": (user.token_version or 0) > 0,
         "detail": "The one used to create your account was only for the first sign-in.", "link": "/account"},
        {"key": "team", "title": "Invite your team", "done": real_people > 0,
         "detail": "Add people with an invite link and pick each person's role.", "link": "/users"},
        {"key": "roles", "title": "Name the roles", "done": renamed, "optional": True,
         "detail": "Optional: call them what your team does, like Picker or Supervisor.", "link": "/settings"},
        {"key": "rules", "title": "Set the stock count rules", "done": rules_saved,
         "detail": "When a difference needs approval, and how many bins to count each day.", "link": "/settings"},
        {"key": "count", "title": "Try a stock count", "done": counted,
         "detail": "Open Stock counts and count one bin, the way your team will on a phone.", "link": "/counts"},
        {"key": "demo", "title": "Turn off demo mode when you go live", "done": not get_settings().demo,
         "detail": "In Render → Environment, set WMS_DEMO to 0. Removes demo accounts and simulated orders.", "link": None},
    ]
    required = [i for i in items if not i.get("optional")]
    return {"items": items, "done": sum(i["done"] for i in required), "total": len(required)}


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=80), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """One box for everything: orders, products, bins (SITE-BIN), and people (admins)."""
    term = q.strip()
    like = f"%{term}%"
    orders = [{"id": o.id, "label": o.number, "sub": o.status if user.is_guest else f"{o.customer} · {o.status}", "link": f"/orders?id={o.id}"}
              for o in db.scalars(select(Order).where(or_(Order.number.ilike(like), *([] if user.is_guest else [Order.customer.ilike(like)])))
                                  .order_by(Order.id.desc()).limit(6))]
    products = [{"id": p.id, "label": p.name, "sub": p.sku, "link": f"/inventory/{p.id}"}
                for p in db.scalars(select(Product).where(or_(Product.sku.ilike(like), Product.name.ilike(like)))
                                    .order_by(Product.sku).limit(6))]
    site, _, code = term.upper().replace("/", "-").replace(" ", "-").partition("-")
    bin_q = select(Location, Warehouse.code).join(Warehouse)
    bin_q = (bin_q.where(Warehouse.code == site, Location.code.ilike(f"{code}%")) if code
             else bin_q.where(Location.code.ilike(f"{term.upper()}%")))
    bins = [{"id": loc.id, "label": f"{wcode} · {loc.code}", "sub": "Bin", "link": f"/inventory?tab=bins&bin={loc.id}"}
            for loc, wcode in db.execute(bin_q.order_by(Warehouse.code, Location.code).limit(6))]
    people = []
    if _rank(user) >= ROLE_RANK[Role.admin]:
        people = [{"id": u.id, "label": u.name, "sub": u.email, "link": "/users"}
                  for u in db.scalars(select(User).where(or_(User.name.ilike(like), User.email.ilike(like))).limit(5))]
    return {"orders": orders, "products": products, "bins": bins, "people": people}


@router.get("/notifications")
def notifications(limit: int = Query(default=20, ge=1, le=50), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Exceptions worth a person's attention: short picks, big count differences, outages,
    agent decisions that need review, and (admins) account requests."""
    q = select(AuditEntry).where(or_(AuditEntry.level.in_(("warning", "critical")),
                                     AuditEntry.action.in_(("user.signup", "user.reset_requested", "count.needs_approval"))))
    if _rank(user) < ROLE_RANK[Role.admin]:
        q = q.where(AuditEntry.action.not_in(("user.signup", "user.reset_requested", "settings.auth", "settings.roles")))
    items = []
    for a in db.scalars(q.order_by(AuditEntry.id.desc()).limit(limit)):
        link = {"order": f"/orders?q={a.entity_id}", "location": "/counts?tab=history", "warehouse": "/warehouses",
                "user": "/users", "purchase_order": "/purchasing"}.get(a.entity, "/activity")
        if a.action == "count.needs_approval":
            link = "/counts?tab=approvals"
        items.append({**audit_out(a), "link": link})
    return {"items": items, "server_time": iso(utcnow())}
