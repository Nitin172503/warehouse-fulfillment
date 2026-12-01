"""Home tasks by role, admin setup checklist, global search and notifications."""

from sqlalchemy import select

from wms.models import Warehouse
from wms.services import counting, fulfillment

from .test_operations import place


def test_home_tasks_depend_on_role(viewer, operator, manager, admin, db_session):
    counting.schedule_cycle_counts(db_session, per_site=2)
    db_session.commit()
    assert viewer.get("/api/home").json()["tasks"] == []
    op = {t["kind"] for t in operator.get("/api/home").json()["tasks"]}
    assert "count" in op and "approve_po" not in op
    north = db_session.scalar(select(Warehouse).where(Warehouse.code == "NORTH"))
    fulfillment.set_online(db_session, north, False, user=None)
    db_session.commit()
    mg = manager.get("/api/home").json()
    assert mg["tasks"][0]["kind"] == "offline" and mg["setup"] is None  # most urgent first; no checklist for managers
    setup = admin.get("/api/home").json()["setup"]
    assert setup["total"] == 5 and {i["key"] for i in setup["items"]} >= {"team", "rules", "demo"}


def test_search_finds_orders_products_and_bins(operator, admin, db_session):
    o = place(db_session, [(1, 1)])
    r = operator.get(f"/api/search?q={o.number}").json()
    assert r["orders"][0]["label"] == o.number
    assert operator.get("/api/search?q=sku-003").json()["products"][0]["sub"] == "SKU-003"
    assert operator.get("/api/search?q=north-a1").json()["bins"]
    assert operator.get("/api/search?q=example.com").json()["people"] == []  # people search is admin-only
    assert admin.get("/api/search?q=example.com").json()["people"]


def test_notifications_show_exceptions(manager, db_session):
    north = db_session.scalar(select(Warehouse).where(Warehouse.code == "NORTH"))
    fulfillment.set_online(db_session, north, False, user=None)
    db_session.commit()
    items = manager.get("/api/notifications").json()["items"]
    assert items and items[0]["level"] == "critical" and items[0]["link"] == "/warehouses"


def test_floor_heat_data_and_bin_pick_list(operator, db_session):
    from .test_operations import run_robots

    o = place(db_session, [(1, 2)])
    alloc = o.allocations[0]
    picks = operator.get(f"/api/allocations?location_id={alloc.location_id}").json()
    assert picks and picks[0]["order"] == o.number and picks[0]["qty"] == 2
    run_robots(db_session)
    north = db_session.scalar(select(Warehouse).where(Warehouse.code == "NORTH"))
    floor = operator.get(f"/api/warehouses/{north.id}/floor").json()
    b = next(b for b in floor["bins"] if b["id"] == alloc.location_id)
    assert b["picks_7d"] == 2 and "last_counted_at" in b and "capacity" in b
