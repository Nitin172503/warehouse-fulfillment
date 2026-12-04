"""Daily summary email for managers and admins (once a day, after 07:00 UTC, when email is set up)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import utcnow
from ..models import ROLE_RANK, Order, PurchaseOrder, Role, StockCount, SystemSetting, User
from . import counting, email, forecasting

KEY = "daily_summary_last_sent"
SEND_AFTER_HOUR = 7


def enabled(db: Session) -> bool:
    row = db.get(SystemSetting, "auth_settings")
    return bool((row.value if row and isinstance(row.value, dict) else {}).get("daily_summary", True))


def build(db: Session) -> tuple[str, str]:
    now = utcnow()
    day_ago = now - timedelta(days=1)
    count = lambda *w: db.scalar(select(func.count()).select_from(Order).where(*w)) or 0  # noqa: E731
    received, shipped = count(Order.created_at >= day_ago), count(Order.shipped_at >= day_ago)
    backordered = count(Order.status == "backordered")
    ready = count(Order.status == "picked")
    low = sorted({s["sku"] for s in forecasting.suggestions(db) if s["suggested_qty"] > 0})
    drafts = db.scalar(select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.status == "draft")) or 0
    approvals = db.scalar(select(func.count()).select_from(StockCount).where(StockCount.status == "awaiting_approval")) or 0
    acc = counting.accuracy(db, days=7)
    lines = [
        f"Orders in the last 24 hours: {received} received, {shipped} shipped.",
        f"Waiting now: {ready} ready to ship, {backordered} backordered.",
        f"Stock: {len(low)} product(s) below the reorder point" + (f" ({', '.join(low[:6])})." if low else "."),
        f"To approve: {drafts} purchase order(s), {approvals} stock count(s).",
        f"Inventory accuracy (7 days): {acc['pct']}% across {acc['counts']} counts." if acc["pct"] is not None else "No stock counts in the last 7 days.",
    ]
    subject = f"Warehouse summary: {received} orders, {shipped} shipped" + (f", {backordered} backordered" if backordered else "")
    return subject, "Here's how the warehouse did in the last 24 hours.\n\n" + "\n\n".join(lines)


def send_daily(db: Session) -> int:
    """Send at most once per UTC day. Returns the number of recipients (0 if skipped)."""
    now = utcnow()
    today = now.date().isoformat()
    row = db.get(SystemSetting, KEY)
    if now.hour < SEND_AFTER_HOUR or (row and row.value == today) or not email.configured() or not enabled(db):
        return 0
    demo = {"admin@example.com", "manager@example.com", "operator@example.com", "viewer@example.com"}
    to = [u.email for u in db.scalars(select(User).where(User.is_active.is_(True), User.approved.is_(True)))
          if ROLE_RANK[Role(u.role)] >= ROLE_RANK[Role.manager] and u.email not in demo]
    if not to:
        return 0
    subject, text = build(db)
    base = (get_settings().public_url or "").rstrip("/")
    if email.send(to, subject, text, button=("Open the dashboard", f"{base}/") if base else None):
        if row is None:
            db.add(SystemSetting(key=KEY, value=today))
        else:
            row.value = today
        return len(to)
    return 0
