"""Orders, robots, outages, purchasing, cameras and forecasting, end to end."""

from sqlalchemy import func, select

from wms.models import Allocation, Location, Order, Stock, StockMovement, Warehouse
from wms.services import demo, forecasting, fulfillment, picking, purchasing, vision
from wms.services.fulfillment import Candidate, plan


def wh(db, code):
    return db.scalar(select(Warehouse).where(Warehouse.code == code))


def run_robots(db, ticks=80, shortfall=None):
    for _ in range(ticks):
        picking.assign_jobs(db)
        picking.advance_robots(db, shortfall)
        db.commit()


def place(db, lines, dest=(15, 85)):
    o = fulfillment.create_order(db, customer="Test", dest=dest, lines=lines, user=None)
    db.commit()
    return o


def assert_ledger_matches_stock(db):
    """Every unit on a shelf is explained by the movement ledger."""
    ledger = dict(db.execute(select(StockMovement.location_id * 100000 + StockMovement.product_id, func.sum(StockMovement.delta))
                             .group_by(StockMovement.location_id, StockMovement.product_id)).all())
    for s in db.scalars(select(Stock)):
        assert s.on_hand == ledger.get(s.location_id * 100000 + s.product_id, 0), (s.location_id, s.product_id)
        assert 0 <= s.reserved


# --- planning (pure) ---------------------------------------------------------------
def test_plan_prefers_one_site_then_splits():
    near, far = Candidate(1, 1.0, {10: 5}), Candidate(2, 5.0, {10: 10, 11: 10})
    assert plan({10: 3}, [near, far]) == ({1: {10: 3}}, {})
    assert plan({10: 1, 11: 1}, [near, far]) == ({2: {10: 1, 11: 1}}, {})  # whole order beats a split
    result, left = plan({10: 12}, [near, far])
    assert sum(q for l in result.values() for q in l.values()) == 12 and not left
    assert plan({10: 99}, [near, far])[1] == {10: 84}


# --- orders & robots -----------------------------------------------------------------
def test_order_routes_to_nearest_site_and_robots_pick_it(db_session):
    db = db_session
    o = place(db, [(1, 2), (2, 1)], dest=(15, 85))
    assert {a.warehouse_id for a in o.allocations} == {wh(db, "NORTH").id}
    assert o.status == "allocated"
    run_robots(db)
    db.refresh(o)
    assert o.status == "picked" and all(a.status == "picked" for a in o.allocations)
    fulfillment.ship_order(db, o, user=None)
    db.commit()
    assert o.status == "shipped"
    assert_ledger_matches_stock(db)


def test_backorder_filled_when_purchase_order_arrives(db_session):
    db = db_session
    total = db.scalar(select(func.sum(Stock.on_hand)).where(Stock.product_id == 12))
    o = place(db, [(12, total + 5)])
    assert o.status == "backordered" and fulfillment.unallocated(o) == {12: 5}
    po = purchasing.create_po(db, wh(db, "SOUTH"), [(12, 20)], user=None)
    purchasing.approve(db, po, None)
    purchasing.receive(db, po, None, user=None)
    db.commit()
    o = fulfillment.load_order(db, o.id)
    assert not fulfillment.unallocated(o) and o.status == "allocated"
    assert_ledger_matches_stock(db)


def test_cancel_releases_reservations(db_session):
    db = db_session
    before = db.scalar(select(func.sum(Stock.reserved)))
    o = place(db, [(1, 3)])
    assert db.scalar(select(func.sum(Stock.reserved))) == before + 3
    fulfillment.cancel_order(db, o, user=None)
    db.commit()
    assert o.status == "cancelled" and db.scalar(select(func.sum(Stock.reserved))) == before


def test_cannot_cancel_after_picking_started(operator, db_session):
    o = place(db_session, [(1, 1)])
    run_robots(db_session, ticks=30)
    r = operator.post(f"/api/orders/{o.id}/cancel", json={})
    assert r.status_code == 409


def test_outage_moves_queued_work(db_session):
    db = db_session
    o = place(db, [(3, 2)], dest=(15, 85))
    north = wh(db, "NORTH")
    assert {a.warehouse_id for a in o.allocations if a.status == "reserved"} == {north.id}
    moved = fulfillment.set_online(db, north, False, user=None)
    db.commit()
    o = fulfillment.load_order(db, o.id)
    assert moved == 1 and o.reroute_count == 1
    live = [a for a in o.allocations if a.status == "reserved"]
    assert live and all(a.warehouse_id != north.id for a in live)
    north_reserved = db.scalar(select(func.sum(Stock.reserved)).join(Location).where(Location.warehouse_id == north.id))
    assert not north_reserved


def test_short_pick_corrects_bin_and_reroutes(db_session):
    db = db_session
    o = place(db, [(4, 3)])
    alloc = o.allocations[0]
    run_robots(db, shortfall=lambda a: a.qty if a.id == alloc.id else 0)  # bin is physically empty
    db.refresh(alloc)
    assert alloc.status == "short" and alloc.picked_qty == 0
    stock = db.scalar(select(Stock).where(Stock.location_id == alloc.location_id, Stock.product_id == 4))
    assert stock.on_hand == 0
    o = fulfillment.load_order(db, o.id)
    assert sum(a.covers for a in o.allocations) == 3  # shortfall re-allocated elsewhere
    assert_ledger_matches_stock(db)


def test_manual_pick_confirmation(operator, db_session):
    picking_off = place(db_session, [(5, 2)])
    alloc = picking_off.allocations[0]
    r = operator.post(f"/api/allocations/{alloc.id}/pick", json={"picked": 2})
    assert r.status_code == 200 and r.json()["status"] == "picked"


# --- cameras ---------------------------------------------------------------------------
def test_camera_needs_two_confident_matching_counts(db_session):
    db = db_session
    stock = db.scalar(select(Stock).where(Stock.on_hand > 10))
    loc, product = stock.location, stock.product
    real = stock.on_hand - 4
    assert vision.observe(db, loc, product, real, 0.5, "cam") == "low_confidence"
    assert vision.observe(db, loc, product, real, 0.95, "cam") == "pending"
    assert stock.on_hand == real + 4
    assert vision.observe(db, loc, product, real, 0.95, "cam") == "adjusted"
    db.commit()
    assert stock.on_hand == real
    assert vision.observe(db, loc, product, real, 0.95, "cam") == "match"


def test_demo_shrinkage_is_caught(db_session):
    db = db_session
    state = demo.DemoState(seed=1)
    state.shrink(db)
    (stock_id, lost), = state.hidden_loss.items()
    for _ in range(3):
        state.camera_sweep(db, fraction=1.0)
        db.commit()
    assert stock_id not in state.hidden_loss  # two sweeps confirmed the loss and fixed the count


# --- forecasting & replenishment -------------------------------------------------------
def test_forecast_and_replenishment_drafts_purchase_orders(db_session):
    db = db_session
    summary = forecasting.run_forecast(db)
    assert summary["products"] == 12 and summary["wape_model"] is not None
    # drain SKU-001 everywhere so it falls below its reorder point
    for s in db.scalars(select(Stock).where(Stock.product_id == 1)):
        s.on_hand = 0
    db.flush()
    pos = forecasting.replenish(db)
    db.commit()
    assert pos and all(po.source == "agent" and po.status == "draft" for po in pos)
    assert any(line.product_id == 1 for po in pos for line in po.lines)
    # open draft POs count toward the position, so a second run doesn't double-order
    assert not [po for po in forecasting.replenish(db) if any(l.product_id == 1 for l in po.lines)]


# --- API surface ------------------------------------------------------------------------
def test_dashboard_inventory_floor_activity(manager, db_session):
    place(db_session, [(1, 1)])
    d = manager.get("/api/dashboard").json()
    assert d["kpis"]["orders_24h"] == 1 and len(d["orders_per_day"]) == 14
    inv = manager.get("/api/inventory").json()
    assert len(inv["items"]) == 12 and {"available", "days_of_cover", "status"} <= set(inv["items"][0])
    floor = manager.get(f"/api/warehouses/{wh(db_session, 'NORTH').id}/floor").json()
    assert len(floor["bins"]) == 64 and len(floor["robots"]) == 3
    assert manager.get("/api/activity?kind=agents").json()[0]["actor"].startswith("agent:")
    orders = manager.get("/api/orders?q=ORD-000001").json()
    assert orders["total"] == 1


def test_adjust_and_movements(operator, db_session):
    stock = db_session.scalar(select(Stock).where(Stock.on_hand > 0))
    r = operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                     "counted": stock.on_hand - 1, "expected": stock.on_hand,
                                                     "reason": "damaged", "note": "cycle count"})
    assert r.json()["delta"] == -1
    moves = operator.get(f"/api/inventory/movements?product_id={stock.product_id}&kind=count").json()
    assert moves[0]["delta"] == -1 and moves[0]["note"] == "cycle count" and moves[0]["reason"] == "damaged"


def test_websocket_pushes_changes(operator, db_session):
    with operator.websocket_connect("/api/ws") as ws:
        operator.post("/api/orders", json={"customer": "x", "destination": {"x": 1, "y": 1},
                                           "lines": [{"product_id": 1, "qty": 1}]})
        msg = ws.receive_json()
        assert any(e["type"] in ("order", "activity", "stock", "job") for e in msg["events"])


def test_site_share_is_smoothed_after_go_live(db_session):
    """One early order must not make a site look like it takes all demand (it once drafted a giant PO)."""
    db = db_session
    place(db, [(1, 2)], dest=(50, 45))
    shares = forecasting.warehouse_shares(db)
    central = wh(db, "CENTRAL").id
    assert 0.30 < shares[(central, 1)] < 0.40
    assert not forecasting.replenish(db)  # opening stock is healthy: nothing to order


def test_dashboard_ranges_and_typical_ship_time(manager, db_session):
    from datetime import timedelta

    from wms.db import utcnow

    db = db_session
    fast = place(db, [(1, 1)])
    slow = place(db, [(2, 1)])
    now = utcnow()
    fast.created_at, fast.shipped_at, fast.status = now - timedelta(minutes=5), now - timedelta(minutes=4), "shipped"
    slow.created_at, slow.shipped_at, slow.status = now - timedelta(hours=30), now - timedelta(minutes=1), "shipped"
    db.commit()
    d = manager.get("/api/dashboard").json()
    assert d["kpis"]["median_cycle_s"] == 60  # the 30-hour leftover doesn't count
    assert d["series"]["range"] == "24h" and len(d["series"]["points"]) == 24  # new site: hourly
    assert len(d["trends"]["orders"]) == 24 and sum(d["trends"]["shipped"]) == 2
    assert len(manager.get("/api/dashboard?range=7d").json()["series"]["points"]) == 7
    assert manager.get("/api/dashboard?range=1y").status_code == 422
