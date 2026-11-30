"""Picking: assigning jobs to robots, driving the built-in robot fleet, and recording picks.

The built-in fleet (on by default) moves robots cell by cell along A* routes from the
simulation package. With real robots, a fleet manager instead calls the pick-confirmation
API; operators can also confirm picks by hand from the order screen.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from warehouse.layout import Layout
from warehouse.robots import astar, manhattan

from .. import audit
from ..db import emit, utcnow
from ..models import Allocation, Order, PickJob, Robot, Warehouse
from . import counting, fulfillment, inventory

CELLS_PER_TICK = 2
MOVE_COST = 0.25      # battery % per cell
CHARGE_PER_TICK = 5.0
LOW_BATTERY = 25.0

# demo hook: how many units are physically missing from a bin (shrinkage the system doesn't know about)
PhysicalCheck = Callable[[Allocation], int]


@lru_cache(maxsize=32)
def layout_for(aisles: int, aisle_length: int) -> Layout:
    return Layout.grid(aisles, aisle_length)


def plan_route(warehouse: Warehouse, allocations: list[Allocation], start: tuple[int, int]) -> dict:
    """Nearest-neighbour tour over the pick faces, then back to the dock."""
    layout = layout_for(warehouse.aisles, warehouse.aisle_length)
    by_face: dict[tuple[int, int], list[int]] = {}
    for a in allocations:
        by_face.setdefault((a.location.face_x, a.location.face_y), []).append(a.id)
    path: list[list[int]] = []
    stops: dict[str, list[int]] = {}
    pos, todo = start, list(by_face)
    while todo:
        nxt = min(todo, key=lambda f: manhattan(pos, f))
        todo.remove(nxt)
        path += [list(c) for c in astar(layout, pos, nxt)]
        stops[str(len(path))] = by_face[nxt]  # reached after `len(path)` cells
        pos = nxt
    path += [list(c) for c in astar(layout, pos, layout.dock)]
    return {"path": path, "stops": stops}


def commit_pick(db: Session, alloc: Allocation, picked: int, *, actor: str, user=None) -> None:
    """Record what was actually picked. Fewer than reserved = short pick: the bin count is
    corrected and the shortfall goes back to the fulfillment agent."""
    if alloc.status != "reserved":
        raise fulfillment.OrderError(f"allocation {alloc.id} is already {alloc.status}")
    picked = max(0, min(picked, alloc.qty))
    stock = inventory.stock_row(db, alloc.location_id, alloc.product_id, lock=True)
    order = alloc.order
    stock.reserved = max(0, stock.reserved - alloc.qty)
    taken = min(picked, stock.on_hand)
    stock.on_hand -= taken
    inventory.record_movement(db, stock, -taken, "pick", actor=actor, user=user, reference=order.number)
    alloc.picked_qty = taken
    alloc.status = "picked" if taken >= alloc.qty else "short"
    emit(db, "order", id=order.id)
    if alloc.status == "short":
        loc = alloc.location
        inventory.adjust(db, stock, 0, kind="adjustment", actor=actor, user=user, reference=order.number,
                         note=f"short pick: expected {alloc.qty}, found {taken}", reason="short_pick")
        loc.last_counted_at = utcnow()
        counting.protect_reservations(db, stock, actor=actor, why="short pick")
        audit.record(db, "pick.short", "order", order.number,
                     f"Short pick for {order.number}: {alloc.product.sku} in bin {loc.code} had {taken} of {alloc.qty}",
                     actor=actor, user=user, level="warning")
        db.flush()
        fulfillment.route_order(db, order, reason=f"short pick: {alloc.product.sku} missing at {loc.code}")


def finish_job(db: Session, job: PickJob, robot: Robot | None) -> None:
    job.status = "done"
    job.finished_at = utcnow()
    if robot:
        robot.status = "idle"
        robot.jobs_completed += 1
    order = fulfillment.load_order(db, job.order_id)
    if order:
        fulfillment.refresh_status(db, order)
    emit(db, "job", warehouse_id=job.warehouse_id)


def assign_jobs(db: Session) -> int:
    """Give queued jobs (oldest first) to idle robots with enough battery, per online site."""
    assigned = 0
    for wh in db.scalars(select(Warehouse).where(Warehouse.is_online.is_(True))):
        idle = list(db.scalars(select(Robot).where(Robot.warehouse_id == wh.id, Robot.status == "idle",
                                                   Robot.battery >= LOW_BATTERY).order_by(Robot.code)))
        if not idle:
            continue
        jobs = list(db.scalars(select(PickJob).where(PickJob.warehouse_id == wh.id, PickJob.status == "queued")
                               .order_by(PickJob.created_at, PickJob.id).limit(len(idle))
                               .options(selectinload(PickJob.allocations).selectinload(Allocation.location))
                               .with_for_update(skip_locked=True)))
        for robot, job in zip(idle, jobs):
            live = [a for a in job.allocations if a.status == "reserved"]
            job.route = plan_route(wh, live, (robot.x, robot.y))
            job.robot_id, job.status, job.started_at, job.progress = robot.id, "in_progress", utcnow(), 0
            robot.status = "picking"
            order = fulfillment.load_order(db, job.order_id)
            if order:
                fulfillment.refresh_status(db, order)
            emit(db, "job", warehouse_id=wh.id)
            assigned += 1
    return assigned


def advance_robots(db: Session, physical_shortfall: PhysicalCheck | None = None) -> None:
    """Move every working robot up to CELLS_PER_TICK cells; pick at stops; finish at the dock."""
    for robot in db.scalars(select(Robot).where(Robot.status.in_(("picking", "charging", "idle")))):
        if robot.status == "charging":
            robot.battery = min(100.0, robot.battery + CHARGE_PER_TICK)
            if robot.battery >= 100.0:
                robot.status = "idle"
            emit(db, "robot", warehouse_id=robot.warehouse_id)
            continue
        if robot.status == "idle":
            if robot.battery < LOW_BATTERY:
                robot.status = "charging"
            continue
        job = db.scalar(select(PickJob).where(PickJob.robot_id == robot.id, PickJob.status == "in_progress"))
        if job is None or not job.route:
            robot.status = "idle"
            continue
        path, stops = job.route["path"], job.route["stops"]
        for _ in range(CELLS_PER_TICK):
            if job.progress >= len(path):
                break
            robot.x, robot.y = path[job.progress]
            job.progress += 1
            robot.distance += 1
            robot.battery = max(0.0, robot.battery - MOVE_COST)
            for alloc_id in stops.get(str(job.progress), []):
                alloc = db.get(Allocation, alloc_id)
                if alloc and alloc.status == "reserved":
                    missing = physical_shortfall(alloc) if physical_shortfall else 0
                    commit_pick(db, alloc, alloc.qty - missing, actor=f"robot:{robot.code}")
        emit(db, "robot", warehouse_id=robot.warehouse_id)
        if job.progress >= len(path):
            finish_job(db, job, robot)


def confirm_pick(db: Session, alloc: Allocation, picked: int, user) -> Order:
    """Manual or external-robot pick confirmation. Finishes the job when its last pick is in."""
    commit_pick(db, alloc, picked, actor=audit.actor_of(user), user=user)
    job = alloc.job
    if job.status == "queued":
        job.status, job.started_at = "in_progress", utcnow()
    db.flush()
    if all(a.status != "reserved" for a in job.allocations):
        robot = db.get(Robot, job.robot_id) if job.robot_id else None
        finish_job(db, job, robot)
    order = fulfillment.load_order(db, alloc.order_id)
    fulfillment.refresh_status(db, order)
    return order
