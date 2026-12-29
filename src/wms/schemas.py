"""Request bodies (validated by FastAPI) and shared serializers for responses."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from .models import AuditEntry, Order, PurchaseOrder, ReturnOrder, User


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    admin: bool = False  # the administrator sign-in page: only admins get in


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    note: str | None = Field(default=None, max_length=255)


class ForgotIn(BaseModel):
    email: EmailStr


class RedeemIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=10, max_length=200)


class ApproveIn(BaseModel):
    role: str = Field(default="viewer", pattern="^(viewer|operator|manager|admin)$")


class RoleLabelsIn(BaseModel):
    """New display names; leave a field out to keep it, send "" to restore the default."""
    admin: str | None = Field(default=None, max_length=30)
    manager: str | None = Field(default=None, max_length=30)
    operator: str | None = Field(default=None, max_length=30)
    viewer: str | None = Field(default=None, max_length=30)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class AuthSettingsIn(BaseModel):
    allow_signup: bool | None = None
    allow_guest: bool | None = None
    daily_summary: bool | None = None


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=200)


class UserCreateIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(pattern="^(viewer|operator|manager|admin)$")
    password: str | None = Field(default=None, min_length=10, max_length=200)  # omit to send an invite link instead


class UserUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = Field(default=None, pattern="^(viewer|operator|manager|admin)$")
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=200)


class WarehouseCreateIn(BaseModel):
    code: str = Field(min_length=2, max_length=20, pattern="^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)
    aisles: int = Field(default=4, ge=1, le=12)
    aisle_length: int = Field(default=8, ge=2, le=30)
    robots: int = Field(default=3, ge=0, le=20)


class ProductIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40, pattern="^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=160)
    unit_cost: float = Field(default=0, ge=0)
    lead_time_days: int = Field(default=3, ge=0, le=180)
    service_level: float = Field(default=0.95, ge=0.5, le=0.999)
    track_expiry: bool = False


class ProductUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    unit_cost: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0, le=180)
    service_level: float | None = Field(default=None, ge=0.5, le=0.999)
    is_active: bool | None = None
    track_expiry: bool | None = None


class LineIn(BaseModel):
    product_id: int
    qty: int = Field(gt=0, le=10_000)


class Point(BaseModel):
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)


class OrderCreateIn(BaseModel):
    """Give `customer_id` (ships to their saved address), or a `customer` name (found or created)."""
    customer_id: int | None = None
    customer: str | None = Field(default=None, min_length=1, max_length=160)
    destination: Point | None = None
    lines: list[LineIn] = Field(min_length=1, max_length=50)


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    postcode: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=80)
    x: float = Field(default=50, ge=0, le=100)
    y: float = Field(default=50, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)


class CustomerUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    postcode: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=80)
    x: float | None = Field(default=None, ge=0, le=100)
    y: float | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)


class PickIn(BaseModel):
    picked: int = Field(ge=0)


class AdjustIn(BaseModel):
    location_id: int
    product_id: int
    counted: int = Field(ge=0)
    expected: int | None = Field(default=None, ge=0, description="The on-hand number the person saw; refused if it changed")
    reason: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=255)


class TransferIn(BaseModel):
    product_id: int
    from_location_id: int
    to_location_id: int
    qty: int = Field(gt=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=255)


class LocationUpdateIn(BaseModel):
    capacity: int | None = Field(default=None, ge=0, le=10_000_000)


class CountCreateIn(BaseModel):
    location_id: int
    product_id: int


class AisleCountIn(BaseModel):
    warehouse_id: int
    aisles: list[str] = Field(min_length=1, max_length=26)


class CountSubmitIn(BaseModel):
    counted: int = Field(ge=0)
    reason: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=255)


class DecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=255)


class InventorySettingsIn(BaseModel):
    approval_units: int | None = Field(default=None, ge=0, le=1_000_000)
    approval_value: float | None = Field(default=None, ge=0)
    daily_counts_per_site: int | None = Field(default=None, ge=0, le=200)
    stale_count_days: int | None = Field(default=None, ge=1, le=365)
    auto_count: bool | None = None
    expiry_warning_days: int | None = Field(default=None, ge=1, le=365)


class ImportRow(BaseModel):
    warehouse: str = Field(max_length=20)
    location: str = Field(max_length=20)
    sku: str = Field(max_length=40)
    counted: int = Field(ge=0)


class ImportIn(BaseModel):
    rows: list[ImportRow] = Field(min_length=1, max_length=5000)
    dry_run: bool = True


class POCreateIn(BaseModel):
    warehouse_id: int
    supplier: str = Field(default="Default supplier", max_length=160)
    lines: list[LineIn] = Field(min_length=1, max_length=100)


class LotIn(BaseModel):
    lot_code: str | None = Field(default=None, max_length=40)
    expiry_date: date | None = None


class POReceiveIn(BaseModel):
    lines: dict[int, int] | None = None  # PO line id -> good units received; omit to receive everything outstanding
    damaged: dict[int, int] | None = None  # PO line id -> units that arrived broken (recorded, never stocked)
    location_id: int | None = None  # put every good unit in this bin instead of the automatic put-away
    lots: dict[int, LotIn] | None = None  # PO line id -> lot code and expiry (products that track expiry)


class POCloseShortIn(BaseModel):
    note: str | None = Field(default=None, max_length=200)


class ReturnCreateIn(BaseModel):
    order_id: int
    lines: list[LineIn] = Field(min_length=1, max_length=100)
    reason: Literal["damaged", "wrong_item", "not_needed", "late", "other"] = "other"
    note: str | None = Field(default=None, max_length=255)
    warehouse_id: int | None = None  # where it comes back to; default: the site it shipped from


class ReturnDecisionIn(BaseModel):
    restock: int = Field(ge=0, le=10_000)
    scrap: int = Field(default=0, ge=0, le=10_000)


class ReturnReceiveIn(BaseModel):
    lines: dict[int, ReturnDecisionIn] | None = None  # return line id -> what to do; omit to restock everything


class ObservationIn(BaseModel):
    warehouse: str
    location: str
    sku: str
    counted: int = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    camera: str = Field(default="handheld", max_length=60)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def user_status(u: User) -> str:
    if u.is_guest:
        return "active"
    if not u.approved:
        return "pending"
    if not u.is_active:
        return "deactivated"
    return "active" if u.has_password else "invited"


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active,
            "guest": u.is_guest, "status": user_status(u), "reset_requested_at": iso(u.reset_requested_at),
            "created_at": iso(u.created_at), "last_login_at": iso(u.last_login_at)}


def order_summary(o: Order, product_names: dict[int, str] | None = None) -> dict:
    names = product_names or {}
    return {
        "id": o.id, "number": o.number, "customer": o.customer, "customer_id": o.customer_id, "status": o.status, "source": o.source,
        "destination": {"x": o.dest_x, "y": o.dest_y}, "created_at": iso(o.created_at),
        "picked_at": iso(o.picked_at), "shipped_at": iso(o.shipped_at), "reroute_count": o.reroute_count,
        "units": sum(l.qty for l in o.lines),
        "items": [{"product_id": l.product_id, "name": names.get(l.product_id), "qty": l.qty} for l in o.lines],
        "warehouses": sorted({a.warehouse_id for a in o.allocations if a.status != "cancelled"}),
    }


def po_out(po: PurchaseOrder) -> dict:
    return {
        "id": po.id, "number": po.number, "warehouse_id": po.warehouse_id, "supplier": po.supplier, "status": po.status,
        "source": po.source, "reason": po.reason, "expected_date": po.expected_date.isoformat() if po.expected_date else None,
        "created_at": iso(po.created_at), "ordered_at": iso(po.ordered_at), "received_at": iso(po.received_at),
        "units": sum(l.qty for l in po.lines),
        "value": round(sum(l.qty * l.product.unit_cost for l in po.lines), 2),
        "lines": [{"id": l.id, "product_id": l.product_id, "sku": l.product.sku, "name": l.product.name,
                   "qty": l.qty, "received_qty": l.received_qty, "damaged_qty": l.damaged_qty,
                   "track_expiry": l.product.track_expiry} for l in po.lines],
    }


def return_out(r: ReturnOrder) -> dict:
    return {
        "id": r.id, "number": r.number, "order_id": r.order_id, "order": r.order.number if r.order else None,
        "customer": r.customer, "warehouse_id": r.warehouse_id, "warehouse": r.warehouse.code if r.warehouse else None,
        "status": r.status, "reason": r.reason, "note": r.note, "created_at": iso(r.created_at),
        "received_at": iso(r.received_at), "units": sum(l.qty for l in r.lines),
        "lines": [{"id": l.id, "product_id": l.product_id, "sku": l.product.sku, "name": l.product.name, "qty": l.qty,
                   "restocked_qty": l.restocked_qty, "scrapped_qty": l.scrapped_qty} for l in r.lines],
    }


def audit_out(a: AuditEntry) -> dict:
    return {"id": a.id, "created_at": iso(a.created_at), "actor": a.actor, "action": a.action, "entity": a.entity,
            "entity_id": a.entity_id, "summary": a.summary, "level": a.level, "detail": a.detail}
