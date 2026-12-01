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
from ..services.seed import DEMO_USERS

router = APIRouter(prefix="/api", tags=["workspace"])


def _rank(user: User) -> int:
    return ROLE_RANK[Role(user.role)]


def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@router.get("/home")
def home(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The tasks waiting for this person, by role, most urgent first."""
    today = utcnow().date()
    r = _rank(user)
    tasks: list[dict] = []

    def add(n: int, title: str, detail: str, link: str, kind: str, level: str = "info") -> None:
        if n:
            tasks.append({"count": n, "title": title, "detail": detail, "link": link, "kind": kind, "level": level})

    if r >= ROLE_RANK[Role.operator]:
        overdue = _count(db, StockCount, StockCount.status == "open", StockCount.due_date < today)
        due = _count(db, StockCount, StockCount.status == "open")
        add(due, "Bins to count", f"{overdue} overdue" if overdue else "Today's cycle counts", "/counts", "count",
            "warning" if overdue else "info")
        add(_count(db, Order, Order.status == "picked"), "Orders ready to ship", "Picked and waiting at the dock", "/orders?status=picked", "ship")
        add(_count(db, PurchaseOrder, PurchaseOrder.status == "ordered"), "Deliveries to receive",
            "Purchase orders sent to suppliers", "/purchasing?status=ordered", "receive")
        add(_count(db, Order, Order.status == "backordered"), "Backordered orders", "Waiting for stock", "/orders?status=backordered",
            "backorder", "warning")
    if r >= ROLE_RANK[Role.manager]:
        add(_count(db, StockCount, StockCount.status == "awaiting_approval"), "Counts to approve",
            "Large differences found by your team", "/counts?tab=approvals", "approve_count", "warning")
        add(_count(db, PurchaseOrder, PurchaseOrder.status == "draft"), "Purchase orders to approve",
            "Drafted by the replenishment agent or your team", "/purchasing?status=draft", "approve_po")
        add(_count(db, Warehouse, Warehouse.is_online.is_(False)), "Sites offline", "Orders ship from the other sites",
            "/warehouses", "offline", "critical")
    if r >= ROLE_RANK[Role.admin]:
        add(_count(db, User, User.approved.is_(False)), "Account requests", "People asking to join", "/users", "people")
        add(_count(db, User, User.reset_requested_at.is_not(None)), "Password resets", "Send them a reset link", "/users", "reset")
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
    orders = [{"id": o.id, "label": o.number, "sub": f"{o.customer} · {o.status}", "link": f"/orders?id={o.id}"}
              for o in db.scalars(select(Order).where(or_(Order.number.ilike(like), Order.customer.ilike(like)))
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
