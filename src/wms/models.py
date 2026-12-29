"""Database tables.

Stock is kept twice on purpose: `Stock` holds current on-hand/reserved per bin for fast
reads, and `StockMovement` is the append-only ledger that explains every change. Both are
written in the same transaction by `services.inventory`.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, true, false, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow


class Role(str, enum.Enum):
    viewer = "viewer"      # read everything
    operator = "operator"  # + create orders, receive deliveries, count stock, confirm picks
    manager = "manager"    # + approve purchase orders, products, take sites offline, run forecasts
    admin = "admin"        # + users, warehouses, demo controls


ROLE_RANK = {Role.viewer: 0, Role.operator: 1, Role.manager: 2, Role.admin: 3}


class OrderStatus(str, enum.Enum):
    allocated = "allocated"      # stock reserved, waiting for a robot
    picking = "picking"          # a robot is on it
    backordered = "backordered"  # some quantity has no stock anywhere yet
    picked = "picked"            # everything picked; ready to ship
    shipped = "shipped"
    cancelled = "cancelled"


class User(Base):
    __tablename__ = "users"
    is_guest = False  # True only on the stand-in made by guest.guest_user(), which is never saved
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=Role.viewer.value)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())  # False = sign-up request
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # bump to sign out everywhere
    reset_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # "forgot password" pressed

    @property
    def has_password(self) -> bool:
        return self.password_hash.startswith("$2")  # invited users have no password until they set one


class AuthToken(Base):
    """One-time links: invitations (set your first password) and password resets.
    Only a SHA-256 of the token is stored, so a database leak can't be used to sign in."""

    __tablename__ = "auth_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # invite | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id])


class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    x: Mapped[float] = mapped_column(Float)  # position on the delivery map (km grid)
    y: Mapped[float] = mapped_column(Float)
    aisles: Mapped[int] = mapped_column(Integer, default=4)
    aisle_length: Mapped[int] = mapped_column(Integer, default=8)
    is_online: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    locations: Mapped[list[Location]] = relationship(back_populates="warehouse", cascade="all, delete-orphan")
    robots: Mapped[list[Robot]] = relationship(back_populates="warehouse", cascade="all, delete-orphan")


class Location(Base):
    """A shelf bin. (x, y) is the shelf cell; (face_x, face_y) the aisle cell a robot picks from."""

    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("warehouse_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    x: Mapped[int] = mapped_column(Integer)
    y: Mapped[int] = mapped_column(Integer)
    face_x: Mapped[int] = mapped_column(Integer)
    face_y: Mapped[int] = mapped_column(Integer)
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)  # max units in the bin; None = no limit
    last_counted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    warehouse: Mapped[Warehouse] = relationship(back_populates="locations")


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=3)
    service_level: Mapped[float] = mapped_column(Float, default=0.95, server_default="0.95")  # target chance of not running out
    track_expiry: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # lots with expiry dates
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Stock(Base):
    __tablename__ = "stock"
    __table_args__ = (UniqueConstraint("location_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    on_hand: Mapped[int] = mapped_column(Integer, default=0)
    reserved: Mapped[int] = mapped_column(Integer, default=0)

    location: Mapped[Location] = relationship()
    product: Mapped[Product] = relationship()

    @property
    def available(self) -> int:
        return max(0, self.on_hand - self.reserved)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    delta: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))  # receipt | pick | adjustment | count | vision | transfer | return
    reason: Mapped[str | None] = mapped_column(String(20), nullable=True)  # damaged | lost | found | miscount | expired | ...
    reference: Mapped[str | None] = mapped_column(String(60), nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor: Mapped[str] = mapped_column(String(60))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("stock_lots.id", ondelete="SET NULL"), nullable=True, index=True)


class StockLot(Base):
    """Part of one bin's stock that came from one batch, with its expiry date.

    Only products with `track_expiry` get lots. The lots in a bin never add up to more than the
    bin's on-hand; any difference is stock without a known lot (from before tracking started,
    or found by a count). Empty lots are kept so the ledger can still say where a lot went.
    """

    __tablename__ = "stock_lots"
    __table_args__ = (UniqueConstraint("location_id", "product_id", "lot_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    lot_code: Mapped[str] = mapped_column(String(40))
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    qty: Mapped[int] = mapped_column(Integer, default=0)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    location: Mapped[Location] = relationship()
    product: Mapped[Product] = relationship()


class Customer(Base):
    """Who orders are shipped to. (x, y) is the delivery point on the network map (km grid)."""

    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    postcode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    x: Mapped[float] = mapped_column(Float, default=50.0)
    y: Mapped[float] = mapped_column(Float, default=50.0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    customer: Mapped[str] = mapped_column(String(160))  # name at the time of ordering (kept if the customer is renamed)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)
    dest_x: Mapped[float] = mapped_column(Float)
    dest_y: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), index=True, default=OrderStatus.allocated.value)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | demo | api
    reroute_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    picked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    lines: Mapped[list[OrderLine]] = relationship(back_populates="order", cascade="all, delete-orphan")
    allocations: Mapped[list[Allocation]] = relationship(back_populates="order")
    jobs: Mapped[list[PickJob]] = relationship(back_populates="order")


class OrderLine(Base):
    __tablename__ = "order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    qty: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


class PickJob(Base):
    """One robot trip: every allocation of one order in one warehouse."""

    __tablename__ = "pick_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    robot_id: Mapped[int | None] = mapped_column(ForeignKey("robots.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued | in_progress | done | cancelled
    route: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # {"path": [[x,y],...], "stops": {"idx": [alloc ids]}}
    progress: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    order: Mapped[Order] = relationship(back_populates="jobs")
    warehouse: Mapped[Warehouse] = relationship()
    allocations: Mapped[list[Allocation]] = relationship(back_populates="job")


class Allocation(Base):
    """Units of one product reserved in one bin for one order."""

    __tablename__ = "allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    pick_job_id: Mapped[int] = mapped_column(ForeignKey("pick_jobs.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer)
    picked_qty: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="reserved")  # reserved | picked | short | cancelled

    order: Mapped[Order] = relationship(back_populates="allocations")
    job: Mapped[PickJob] = relationship(back_populates="allocations")
    location: Mapped[Location] = relationship()
    product: Mapped[Product] = relationship()

    @property
    def covers(self) -> int:
        """Units of demand this allocation satisfies (or will)."""
        if self.status == "reserved":
            return self.qty
        if self.status in ("picked", "short"):
            return self.picked_qty
        return 0


class Robot(Base):
    __tablename__ = "robots"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="idle")  # idle | picking | charging | offline
    x: Mapped[int] = mapped_column(Integer, default=0)
    y: Mapped[int] = mapped_column(Integer, default=0)
    battery: Mapped[float] = mapped_column(Float, default=100.0)
    distance: Mapped[int] = mapped_column(Integer, default=0)
    jobs_completed: Mapped[int] = mapped_column(Integer, default=0)

    warehouse: Mapped[Warehouse] = relationship(back_populates="robots")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    supplier: Mapped[str] = mapped_column(String(160), default="Default supplier")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | ordered | received | cancelled
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | agent
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    warehouse: Mapped[Warehouse] = relationship()
    lines: Mapped[list[POLine]] = relationship(back_populates="po", cascade="all, delete-orphan")


class POLine(Base):
    __tablename__ = "po_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer)
    received_qty: Mapped[int] = mapped_column(Integer, default=0)
    damaged_qty: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # arrived broken; not stocked

    po: Mapped[PurchaseOrder] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


class ReturnOrder(Base):
    """A customer sending items back from a shipped order. Opened when the customer asks, received
    when the parcel arrives: each unit is either restocked (back on a shelf) or scrapped."""
    __tablename__ = "returns"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)  # where it comes back to
    customer: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open | received | cancelled
    reason: Mapped[str] = mapped_column(String(20), default="other")  # damaged | wrong_item | not_needed | late | other
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    order: Mapped[Order] = relationship()
    warehouse: Mapped[Warehouse] = relationship()
    lines: Mapped[list[ReturnLine]] = relationship(back_populates="ret", cascade="all, delete-orphan")


class ReturnLine(Base):
    __tablename__ = "return_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey("returns.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer)
    restocked_qty: Mapped[int] = mapped_column(Integer, default=0)
    scrapped_qty: Mapped[int] = mapped_column(Integer, default=0)

    ret: Mapped[ReturnOrder] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


class StockCount(Base):
    """One count of one product in one bin: scheduled cycle counts, ad-hoc counts and imports.

    Lifecycle: open (scheduled, not counted yet) -> done, or -> awaiting_approval when the
    difference is large -> done (approved) / rejected. `expected` is the system quantity at the
    moment the count was submitted; `variance` = counted - expected.
    """

    __tablename__ = "stock_counts"
    __table_args__ = (Index("ix_counts_status_due", "status", "due_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # cycle | manual | import | recount
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | awaiting_approval | done | rejected | skipped
    priority_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)  # why it was scheduled
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    first_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # blind count that differed; asked to recount
    expected: Mapped[int | None] = mapped_column(Integer, nullable=True)
    counted: Mapped[int | None] = mapped_column(Integer, nullable=True)
    variance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    counted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    counted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(255), nullable=True)

    warehouse: Mapped[Warehouse] = relationship()
    location: Mapped[Location] = relationship()
    product: Mapped[Product] = relationship()
    counted_by: Mapped[User | None] = relationship(foreign_keys=[counted_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class VisionObservation(Base):
    __tablename__ = "vision_observations"
    __table_args__ = (Index("ix_vision_loc_prod_time", "location_id", "product_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    camera: Mapped[str] = mapped_column(String(60))
    counted: Mapped[int] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float)
    system_count: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20))  # match | pending | adjusted | low_confidence


class DemandHistory(Base):
    """Units ordered per product per day: imported history plus what the system has recorded."""

    __tablename__ = "demand_history"
    __table_args__ = (UniqueConstraint("product_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    day: Mapped[date] = mapped_column(Date)
    qty: Mapped[int] = mapped_column(Integer)


class Forecast(Base):
    __tablename__ = "forecasts"
    __table_args__ = (Index("ix_forecast_product_day", "product_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    day: Mapped[date] = mapped_column(Date)
    qty: Mapped[float] = mapped_column(Float)
    sigma: Mapped[float] = mapped_column(Float)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEntry(Base):
    """Who did what and why: people and agents alike."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(60))  # "user:<email>" | "agent:fulfillment" | "robot:<code>" ...
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(40), index=True)
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[str] = mapped_column(String(400))
    level: Mapped[str] = mapped_column(String(10), default="info")  # info | warning | critical
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
