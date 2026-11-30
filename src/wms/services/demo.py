"""Demo mode: keeps a public demo lively without anyone at the controls.

- generates customer orders at a steady rate;
- makes units silently go missing from shelves (shrinkage) so cameras and robots have
  something to catch;
- simulates shelf cameras with realistic noise and occlusion;
- "autopilot": ships picked orders, approves the agent's purchase orders and delivers them
  after a short delay, standing in for the people who would do that in a real warehouse.

Never enabled unless WMS_DEMO=1.
"""

from __future__ import annotations

import random
import threading
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, selectinload

from ..db import utcnow
from ..models import Allocation, Location, Order, Product, PurchaseOrder, Stock, StockCount, Warehouse
from . import counting, fulfillment, inventory, purchasing, vision

AUTOPILOT = "agent:demo-autopilot"
CUSTOMERS = ["Acme Retail", "Northwind", "Blue Harbor Co.", "Lumen Labs", "Riverside Market", "Oakline Goods",
             "Peak Outdoor", "City Books", "Harbor Kitchen", "Nova Fitness", "Willow & Co.", "Summit Office"]


class DemoState:
    def __init__(self, seed: int | None = None) -> None:
        self.rng = random.Random(seed)
        self.hidden_loss: dict[int, int] = {}  # stock id -> units physically missing
        self.lock = threading.Lock()

    # --- shrinkage, seen by robots and cameras but not the system ------------
    def physical_shortfall(self, alloc: Allocation) -> int:
        """Units a robot will find missing for this pick."""
        db = object_session(alloc)
        stock = db.scalar(select(Stock).where(Stock.location_id == alloc.location_id, Stock.product_id == alloc.product_id))
        if stock is None:
            return 0
        with self.lock:
            lost = self.hidden_loss.get(stock.id, 0)
            missing = alloc.qty - min(alloc.qty, max(0, stock.on_hand - lost)) if lost else 0
            if missing:  # the robot saw the real count; the pick corrects the bin
                self.hidden_loss.pop(stock.id, None)
        return missing

    def after_pick_or_fix(self, stock_id: int) -> None:
        with self.lock:
            self.hidden_loss.pop(stock_id, None)

    def shrink(self, db: Session) -> None:
        rows = list(db.scalars(select(Stock).where(Stock.on_hand > 3)))
        if not rows:
            return
        s = self.rng.choice(rows)
        with self.lock:
            lost = min(s.on_hand, self.hidden_loss.get(s.id, 0) + self.rng.randint(1, 4))
            self.hidden_loss[s.id] = lost

    def camera_sweep(self, db: Session, fraction: float = 0.15) -> None:
        rows = list(db.execute(
            select(Stock, Location, Product).join(Location, Stock.location_id == Location.id)
            .join(Product, Stock.product_id == Product.id).join(Warehouse, Location.warehouse_id == Warehouse.id)
            .where(Warehouse.is_online.is_(True))
        ).all())
        for stock, loc, product in self.rng.sample(rows, max(1, int(len(rows) * fraction))) if rows else []:
            with self.lock:
                true = max(0, stock.on_hand - self.hidden_loss.get(stock.id, 0))
            count, conf = true, self.rng.uniform(0.88, 0.99)
            if self.rng.random() < 0.05:   # someone walked in front of the camera
                count, conf = max(0, true + self.rng.randint(-5, 5)), self.rng.uniform(0.3, 0.7)
            elif self.rng.random() < 0.02:  # off-by-one miscount
                count = max(0, true + self.rng.choice([-1, 1]))
            camera = f"{loc.code[0]}-aisle"
            if vision.observe(db, loc, product, count, conf, f"{loc.warehouse.code}-{camera}") == "adjusted":
                self.after_pick_or_fix(stock.id)

    # --- customers -------------------------------------------------------------
    def generate_order(self, db: Session) -> Order:
        products = list(db.scalars(select(Product).where(Product.is_active.is_(True)).order_by(Product.id)))
        weights = [1 / (i + 1) ** 0.8 for i in range(len(products))]
        lines: dict[int, int] = {}
        for p in self.rng.choices(products, weights=weights, k=self.rng.randint(1, 3)):
            lines[p.id] = lines.get(p.id, 0) + self.rng.randint(1, 3)
        return fulfillment.create_order(db, customer=self.rng.choice(CUSTOMERS),
                                        dest=(self.rng.uniform(0, 100), self.rng.uniform(0, 100)),
                                        lines=list(lines.items()), user=None, source="demo")

    # --- autopilot ---------------------------------------------------------------
    def autopilot(self, db: Session) -> None:
        now = utcnow()
        for order in db.scalars(select(Order).where(Order.status == "picked", Order.picked_at < now - timedelta(seconds=45))):
            fulfillment.ship_order(db, order, user=None, actor=AUTOPILOT)
        for po in db.scalars(select(PurchaseOrder).where(PurchaseOrder.status == "draft", PurchaseOrder.source == "agent",
                                                         PurchaseOrder.created_at < now - timedelta(minutes=3))
                             .options(selectinload(PurchaseOrder.lines))):
            purchasing.approve(db, po, user=None, actor=AUTOPILOT,
                               note="auto-approved: demo mode, nobody reviewed it within 3 minutes")
        for po in db.scalars(select(PurchaseOrder).where(PurchaseOrder.status == "ordered",
                                                         PurchaseOrder.ordered_at < now - timedelta(minutes=2))
                             .options(selectinload(PurchaseOrder.lines))):
            purchasing.receive(db, po, None, user=None, actor=AUTOPILOT)
        # cycle counts nobody did by the end of their day: count them (twice, like a person would)
        for task in db.scalars(select(StockCount).where(StockCount.status == "open", StockCount.due_date < now.date())
                               .limit(20)):
            stock = inventory.stock_row(db, task.location_id, task.product_id)
            true = max(0, stock.on_hand - self.hidden_loss.get(stock.id, 0))
            for _ in range(2):
                if counting.submit_task(db, task, true, user=None, reason="lost", actor=AUTOPILOT) != "recount":
                    break
            self.hidden_loss.pop(stock.id, None)
