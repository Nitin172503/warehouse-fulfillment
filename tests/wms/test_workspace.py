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


def test_home_cards_have_previews_and_ship_all(operator, db_session):
    from .test_operations import run_robots

    a, b = place(db_session, [(1, 1)]), place(db_session, [(2, 1)])
    run_robots(db_session)
    home = operator.get("/api/home").json()
    ship = next(t for t in home["tasks"] if t["kind"] == "ship")
    assert ship["count"] >= 2 and ship["preview"] and ship["oldest_at"] and ship["action"]["post"] == "/api/orders/ship-ready"
    r = operator.post("/api/orders/ship-ready", json={})
    assert r.status_code == 200 and {a.number, b.number} <= set(r.json()["numbers"])
    assert all(t["kind"] != "ship" for t in operator.get("/api/home").json()["tasks"])


def test_count_card_shows_progress(operator, db_session):
    counting.schedule_cycle_counts(db_session, per_site=2)
    db_session.commit()
    card = next(t for t in operator.get("/api/home").json()["tasks"] if t["kind"] == "count")
    assert card["progress"]["total"] == 6 and card["progress"]["done"] == 0 and len(card["preview"]) == 3


def test_viewer_cannot_ship_all(viewer):
    assert viewer.post("/api/orders/ship-ready", json={}).status_code == 403
