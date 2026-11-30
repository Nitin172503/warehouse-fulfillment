"""Initial data: three warehouses with bins and robots, a product catalog, opening stock,
eight weeks of imported sales history, and (demo mode only) demo accounts."""

from __future__ import annotations

import math
from datetime import timedelta

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from warehouse.layout import Layout
from warehouse.simulation import DOW_FACTORS, PRODUCT_NAMES

from ..db import utcnow
from ..models import DemandHistory, Location, Product, Robot, Role, Stock, User, Warehouse
from ..security import hash_password
from . import forecasting, inventory

SITES = [("NORTH", "North DC", 20, 80), ("CENTRAL", "Central DC", 50, 45), ("SOUTH", "South DC", 80, 15)]
# Demo accounts exist only when WMS_DEMO=1; the login page lists them so visitors can try each role.
DEMO_PASSWORD = "warehouse-demo"
DEMO_USERS = [("admin@example.com", "Avery Admin", Role.admin), ("manager@example.com", "Morgan Manager", Role.manager),
              ("operator@example.com", "Oli Operator", Role.operator), ("viewer@example.com", "Vic Viewer", Role.viewer)]
UNITS_PER_ORDER = 4.0  # 2 lines × 2 units on average


def create_warehouse(db: Session, code: str, name: str, x: float, y: float, *, aisles: int = 4,
                     aisle_length: int = 8, robots: int = 3) -> Warehouse:
    wh = Warehouse(code=code.upper(), name=name, x=x, y=y, aisles=aisles, aisle_length=aisle_length)
    layout = Layout.grid(aisles, aisle_length)
    for loc_code, (lx, ly) in sorted(layout.locations.items()):
        fx, fy = layout.pick_faces[loc_code]
        wh.locations.append(Location(code=loc_code, x=lx, y=ly, face_x=fx, face_y=fy))
    for i in range(robots):
        wh.robots.append(Robot(code=f"{wh.code}-R{i + 1}", x=layout.dock[0], y=layout.dock[1]))
    db.add(wh)
    db.flush()
    return wh


def seed(db: Session, *, demo: bool, orders_per_day: float = 600.0, seed_value: int = 7) -> bool:
    """Populate an empty database. Returns False (and does nothing) if data already exists."""
    if db.scalar(select(func.count()).select_from(Warehouse)):
        return False
    rng = np.random.default_rng(seed_value)
    popularity = 1 / np.arange(1, 13) ** 0.8
    popularity /= popularity.sum()

    products = []
    for i, name in enumerate(PRODUCT_NAMES[:12]):
        p = Product(sku=f"SKU-{i + 1:03d}", name=name, unit_cost=round(float(rng.uniform(4, 60)), 2),
                    lead_time_days=int(rng.integers(2, 5)))
        db.add(p)
        products.append(p)
    db.flush()

    warehouses = [create_warehouse(db, *site) for site in SITES]
    for wh in warehouses:
        bins = list(rng.permutation([l.id for l in wh.locations]))
        locs = {l.id: l for l in wh.locations}
        for p, share in zip(products, popularity):
            daily_here = orders_per_day * UNITS_PER_ORDER * share / len(warehouses)
            per_bin = max(10, math.ceil(daily_here * 6 / 2))  # ~6 days of cover in two bins
            for _ in range(2):
                inventory.receive(db, wh, p, per_bin, actor="system:seed", reference="opening stock",
                                  location=locs[int(bins.pop())])
        biggest = max(s.on_hand for s in db.scalars(select(Stock).join(Location).where(Location.warehouse_id == wh.id)))
        for loc in wh.locations:  # every bin can hold ~1.5× the largest opening stock, in whole hundreds
            loc.capacity = int(math.ceil(biggest * 1.5 / 100) * 100)

    today = utcnow().date()
    for d in range(56, 0, -1):
        day = today - timedelta(days=d)
        for p, share in zip(products, popularity):
            lam = orders_per_day * UNITS_PER_ORDER * share * DOW_FACTORS[day.weekday()]
            db.add(DemandHistory(product_id=p.id, day=day, qty=int(rng.poisson(lam))))

    if demo:
        for email, name, role in DEMO_USERS:
            db.add(User(email=email, name=name, role=role.value, password_hash=hash_password(DEMO_PASSWORD)))
    db.flush()
    forecasting.run_forecast(db)
    return True
