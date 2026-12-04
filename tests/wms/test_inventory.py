"""Inventory reliability: counts vs reservations, conflicts, approvals, cycle counts, transfers,
capacity, lookup, CSV, product detail and settings."""

from sqlalchemy import func, select

from wms.models import Allocation, Location, Product, Stock, StockCount, StockMovement, Warehouse
from wms.services import counting, forecasting, fulfillment, inventory

from .test_operations import assert_ledger_matches_stock, place, run_robots, wh


def bin_of(db, alloc):
    return db.scalar(select(Stock).where(Stock.location_id == alloc.location_id, Stock.product_id == alloc.product_id))


def assert_promises_are_real(db):
    for s in db.scalars(select(Stock)):
        assert s.reserved <= s.on_hand, (s.location_id, s.product_id, s.on_hand, s.reserved)


# --- counts never leave promises the shelf can't keep ----------------------------------------
def test_count_below_reserved_frees_and_reroutes(manager, db_session):
    db = db_session
    o = place(db, [(2, 5)])
    alloc = o.allocations[0]
    stock = bin_of(db, alloc)
    assert stock.reserved >= 5
    r = manager.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                    "counted": 2, "expected": stock.on_hand, "reason": "lost"})
    assert r.status_code == 200 and r.json()["outcome"] == "applied", r.text
    db.expire_all()
    assert_promises_are_real(db)
    o = fulfillment.load_order(db, o.id)
    assert sum(a.covers for a in o.allocations) == 5 and o.reroute_count >= 1  # the rest found elsewhere
    assert_ledger_matches_stock(db)


def test_count_conflict_returns_current_number(operator, db_session):
    stock = db_session.scalar(select(Stock).where(Stock.on_hand > 5))
    r = operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                     "counted": stock.on_hand - 1, "expected": stock.on_hand + 3,
                                                     "reason": "miscount"})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "count_conflict" and detail["current"] == stock.on_hand


def test_difference_needs_reason(operator, db_session):
    stock = db_session.scalar(select(Stock).where(Stock.on_hand > 5))
    r = operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                     "counted": stock.on_hand - 1})
    assert r.status_code == 409 and "reason" in r.json()["detail"]
    r = operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                     "counted": stock.on_hand})  # a match needs no reason
    assert r.status_code == 200 and r.json()["outcome"] == "applied"


def test_large_difference_waits_for_manager(operator, manager, db_session):
    db = db_session
    stock = db.scalar(select(Stock).where(Stock.on_hand > 40).order_by(Stock.id))
    before = stock.on_hand
    r = operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                     "counted": before - 30, "expected": before, "reason": "damaged"})
    assert r.json()["outcome"] == "awaiting_approval"
    db.expire_all()
    assert stock.on_hand == before  # nothing changes until approved
    waiting = manager.get("/api/counts?status=awaiting_approval").json()
    count_id = waiting["items"][0]["id"]
    assert waiting["items"][0]["variance"] == -30
    assert operator.post(f"/api/counts/{count_id}/approve", json={}).status_code == 403
    assert manager.post(f"/api/counts/{count_id}/approve", json={"note": "checked"}).status_code == 200
    db.expire_all()
    assert stock.on_hand == before - 30
    assert_ledger_matches_stock(db)


def test_rejected_count_schedules_recount(operator, manager, db_session):
    stock = db_session.scalar(select(Stock).where(Stock.on_hand > 40))
    operator.post("/api/inventory/adjust", json={"location_id": stock.location_id, "product_id": stock.product_id,
                                                 "counted": 0, "expected": stock.on_hand, "reason": "lost"})
    cid = manager.get("/api/counts?status=awaiting_approval").json()["items"][0]["id"]
    r = manager.post(f"/api/counts/{cid}/reject", json={"note": "recount please"})
    assert r.status_code == 200
    recount = db_session.get(StockCount, r.json()["recount_id"])
    assert recount.status == "open" and recount.source == "recount"


# --- cycle counting ----------------------------------------------------------------------------
def test_cycle_counts_are_blind_and_ask_for_a_recount(operator, db_session):
    db = db_session
    assert counting.schedule_cycle_counts(db, per_site=4) == 12
    db.commit()
    assert counting.schedule_cycle_counts(db, per_site=4) == 0  # once per day
    open_ = operator.get("/api/counts?status=open").json()
    assert open_["summary"]["open"] == 12 and all(c["expected"] is None for c in open_["items"])
    task = db.get(StockCount, open_["items"][0]["id"])
    stock = inventory.stock_row(db, task.location_id, task.product_id)
    right = stock.on_hand
    r = operator.post(f"/api/counts/{task.id}/submit", json={"counted": right + 2})
    assert r.json()["outcome"] == "recount" and r.json()["count"]["expected"] is None
    r = operator.post(f"/api/counts/{task.id}/submit", json={"counted": right - 1})
    assert r.status_code == 409  # still different: needs a reason now
    r = operator.post(f"/api/counts/{task.id}/submit", json={"counted": right - 1, "reason": "lost"})
    assert r.json()["outcome"] == "applied"
    db.expire_all()
    assert stock.on_hand == right - 1 and stock.location.last_counted_at is not None
    task2 = db.get(StockCount, open_["items"][1]["id"])
    s2 = inventory.stock_row(db, task2.location_id, task2.product_id)
    assert operator.post(f"/api/counts/{task2.id}/submit", json={"counted": s2.on_hand}).json()["outcome"] == "match"
    acc = counting.accuracy(db)
    assert acc["counts"] == 2 and acc["pct"] == 50.0


# --- transfers and capacity --------------------------------------------------------------------
def test_transfer_moves_only_unpromised_units(operator, db_session):
    db = db_session
    o = place(db, [(1, 4)])
    src_stock = bin_of(db, o.allocations[0])
    src = src_stock.location
    dst = db.scalar(select(Location).where(Location.warehouse_id == src.warehouse_id, Location.id != src.id,
                                           Location.id.not_in(select(Stock.location_id))))
    too_many = src_stock.available + 1
    r = operator.post("/api/inventory/transfer", json={"product_id": 1, "from_location_id": src.id,
                                                       "to_location_id": dst.id, "qty": too_many})
    assert r.status_code == 409 and "promised" in r.json()["detail"]
    r = operator.post("/api/inventory/transfer", json={"product_id": 1, "from_location_id": src.id,
                                                       "to_location_id": dst.id, "qty": 3, "note": "re-slot"})
    assert r.status_code == 200 and r.json()["reference"].startswith("TRF-")
    moves = db.scalars(select(StockMovement).where(StockMovement.reference == r.json()["reference"])).all()
    assert sorted(m.delta for m in moves) == [-3, 3]
    run_robots(db)  # the original order still picks from the source bin
    db.refresh(o)
    assert o.status == "picked"
    db.expire_all()  # the API changed rows behind this session's back
    assert_ledger_matches_stock(db)


def test_capacity_limits_transfers_and_splits_receipts(manager, db_session):
    db = db_session
    north = wh(db, "NORTH")
    empty = list(db.scalars(select(Location).where(Location.warehouse_id == north.id,
                                                    Location.id.not_in(select(Stock.location_id))).order_by(Location.code)))
    small = empty[0]
    assert manager.patch(f"/api/locations/{small.id}", json={"capacity": 5}).status_code == 200
    src = db.scalar(select(Stock).join(Location).where(Location.warehouse_id == north.id, Stock.on_hand > 10))
    r = manager.post("/api/inventory/transfer", json={"product_id": src.product_id, "from_location_id": src.location_id,
                                                      "to_location_id": small.id, "qty": 6})
    assert r.status_code == 409 and "at most 5" in r.json()["detail"]
    # receipts fill the product's bins to capacity, then spill into empty bins
    product = db.get(Product, 12)
    for loc in db.scalars(select(Location).where(Location.warehouse_id == north.id)):
        loc.capacity = 100
    db.flush()
    plan = inventory.put_away_plan(db, north, product, 250)
    assert sum(q for _, q in plan) == 250 and len(plan) >= 3 and all(q <= 100 for _, q in plan)


# --- finding things ------------------------------------------------------------------------------
def test_lookup_sku_and_bin(viewer, db_session):
    assert viewer.get("/api/inventory/lookup?code=sku-003").json()["type"] == "product"
    loc = db_session.scalar(select(Location).join(Warehouse).where(Warehouse.code == "SOUTH"))
    r = viewer.get(f"/api/inventory/lookup?code=SOUTH-{loc.code}").json()
    assert r["type"] == "bin" and r["location_id"] == loc.id
    assert viewer.get("/api/inventory/lookup?code=zzzz").status_code == 404


def test_product_detail_history_ends_at_current_stock(viewer, db_session):
    place(db_session, [(1, 2)])
    run_robots(db_session)
    d = viewer.get("/api/products/1/detail").json()
    assert d["history"][-1]["on_hand"] == d["on_hand"]
    assert d["history"][0]["on_hand"] == 0  # before opening stock was received
    assert d["bins"] and d["movements"] and "reorder" in d


# --- CSV -----------------------------------------------------------------------------------------
def test_csv_export(viewer):
    for what in ("stock", "bins", "movements"):
        r = viewer.get(f"/api/inventory/export?what={what}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert len(r.text.splitlines()) > 2


def test_csv_import_previews_then_applies(manager, operator, db_session):
    db = db_session
    stock, loc = db.execute(select(Stock, Location).join(Location).where(Stock.on_hand > 3)).first()
    site = db.get(Warehouse, loc.warehouse_id).code
    sku = db.get(Product, stock.product_id).sku
    rows = [{"warehouse": site, "location": loc.code, "sku": sku, "counted": stock.on_hand - 3}]
    assert operator.post("/api/inventory/import", json={"rows": rows}).status_code == 403
    preview = manager.post("/api/inventory/import", json={"rows": rows}).json()
    assert not preview["applied"] and preview["net_change"] == -3
    db.expire_all()
    assert stock.on_hand == rows[0]["counted"] + 3
    bad = manager.post("/api/inventory/import", json={"rows": rows + [{**rows[0], "location": "NOPE"}], "dry_run": False}).json()
    assert not bad["applied"] and bad["errors"]
    done = manager.post("/api/inventory/import", json={"rows": rows, "dry_run": False}).json()
    assert done["applied"]
    db.expire_all()
    assert stock.on_hand == rows[0]["counted"]


# --- rules and alerts ----------------------------------------------------------------------------
def test_inventory_settings_are_admin_only(manager, admin):
    assert manager.patch("/api/settings/inventory", json={"approval_units": 3}).status_code == 403
    r = admin.patch("/api/settings/inventory", json={"approval_units": 3})
    assert r.status_code == 200 and r.json()["approval_units"] == 3


def test_alerts_and_service_level(manager, db_session):
    db = db_session
    counting.schedule_cycle_counts(db, per_site=2)
    db.commit()
    data = manager.get("/api/inventory/alerts").json()
    assert {"alerts", "accuracy", "reasons"} <= set(data)
    assert any(a["kind"] == "stale" for a in data["alerts"])
    rop = lambda: {(s["warehouse_id"], s["product_id"]): s["reorder_point"] for s in forecasting.suggestions(db)}  # noqa: E731
    before = rop()
    manager.patch("/api/products/1", json={"service_level": 0.99})
    db.expire_all()
    after = rop()
    key = next(k for k in before if k[1] == 1)
    assert after[key] > before[key]


def test_short_pick_frees_other_promises_on_the_same_bin(db_session):
    db = db_session
    a = place(db, [(6, 2)])
    alloc = a.allocations[0]
    b = place(db, [(6, 2)])
    same_bin = [x for x in b.allocations if x.location_id == alloc.location_id]
    run_robots(db, shortfall=lambda x: x.qty if x.location_id == alloc.location_id else 0)
    db.expire_all()
    assert_promises_are_real(db)
    for o in (a, b):
        o = fulfillment.load_order(db, o.id)
        assert not fulfillment.unallocated(o) or o.status == "backordered"
    assert same_bin is not None
    assert db.scalar(select(func.count()).select_from(Allocation).where(Allocation.status == "reserved",
                                                                        Allocation.location_id == alloc.location_id)) == 0


def test_manual_count_closes_the_open_cycle_task(manager, db_session):
    db = db_session
    counting.schedule_cycle_counts(db, per_site=1)
    db.commit()
    task = db.scalar(select(StockCount).where(StockCount.status == "open"))
    stock = inventory.stock_row(db, task.location_id, task.product_id)
    r = manager.post("/api/inventory/adjust", json={"location_id": task.location_id, "product_id": task.product_id,
                                                    "counted": stock.on_hand, "expected": stock.on_hand})
    assert r.json()["count"]["id"] == task.id
    db.expire_all()
    assert task.status == "done"


# --- automatic counting by shelf cameras -----------------------------------------------------------
def test_cameras_work_through_the_count_list_when_switched_on(admin, operator, db_session):
    db = db_session
    counting.schedule_cycle_counts(db, per_site=4)
    db.commit()
    assert counting.auto_count(db) == 0  # off by default: people count
    assert any(t["kind"] == "count" for t in operator.get("/api/home").json()["tasks"])
    assert admin.patch("/api/settings/inventory", json={"auto_count": True}).json()["auto_count"] is True
    db.expire_all()
    assert counting.auto_count(db, limit=50) == 12
    db.commit()
    done = db.scalars(select(StockCount).where(StockCount.status == "done")).all()
    assert len(done) == 12 and all(c.note == "Counted by shelf camera" and c.variance == 0 for c in done)
    assert all(t["kind"] != "count" for t in operator.get("/api/home").json()["tasks"])  # nobody needs to count


def test_camera_big_difference_still_needs_a_manager(admin, db_session):
    db = db_session
    stock = db.scalar(select(Stock).where(Stock.on_hand > 50))
    db.add(StockCount(warehouse_id=stock.location.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                      source="cycle", status="open"))
    db.commit()
    admin.patch("/api/settings/inventory", json={"auto_count": True})
    db.expire_all()
    before = stock.on_hand
    original = counting.camera_reading
    counting.camera_reading = lambda s: s.on_hand - 40  # a camera that sees 40 fewer
    try:
        counting.auto_count(db)
        db.commit()
    finally:
        counting.camera_reading = original
    db.expire_all()
    task = db.scalar(select(StockCount).where(StockCount.location_id == stock.location_id))
    assert task.status == "awaiting_approval" and stock.on_hand == before


def test_real_camera_reading_closes_the_open_task(db_session):
    from wms.services import vision

    db = db_session
    stock = db.scalar(select(Stock).where(Stock.on_hand > 5))
    db.add(StockCount(warehouse_id=stock.location.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                      source="cycle", status="open"))
    db.commit()
    assert vision.observe(db, stock.location, stock.product, stock.on_hand, 0.95, "aisle-cam-3") == "match"
    db.commit()
    task = db.scalar(select(StockCount).where(StockCount.location_id == stock.location_id))
    assert task.status == "done" and task.variance == 0 and "aisle-cam-3" in task.note


def test_camera_mismatch_tag_is_live(operator, db_session):
    from wms.services import vision

    db = db_session
    stock = db.scalar(select(Stock).where(Stock.on_hand > 10))
    db.add(StockCount(warehouse_id=stock.location.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                      source="cycle", status="open", priority_reason="A camera saw a different number; fast mover"))
    db.commit()
    card = lambda: next(c for c in operator.get("/api/counts?status=open").json()["items"]  # noqa: E731
                        if c["location_id"] == stock.location_id)
    assert card()["camera_disagrees"] is False  # the old reason alone doesn't count: no camera disagrees now
    assert vision.observe(db, stock.location, stock.product, stock.on_hand - 2, 0.95, "cam") == "pending"
    db.commit()
    assert card()["camera_disagrees"] is True  # latest reading disagrees
    db.add(StockCount(warehouse_id=stock.location.warehouse_id, location_id=stock.location_id, product_id=stock.product_id,
                      source="cycle", status="done"))  # (keeps the open task from being closed by the match below)
    assert vision.observe(db, stock.location, stock.product, stock.on_hand, 0.95, "cam") == "match"
    db.commit()
    assert counting.camera_disagrees(db) == set() or (stock.location_id, stock.product_id) not in counting.camera_disagrees(db)


def test_cameras_count_bins_the_moment_they_are_scheduled(admin, operator, db_session):
    db = db_session
    admin.patch("/api/settings/inventory", json={"auto_count": True})
    db.expire_all()
    assert counting.schedule_cycle_counts(db, per_site=6) == 18
    db.commit()
    assert operator.get("/api/counts?status=open").json()["summary"]["open"] == 0  # nothing waits in a queue
    assert all(t["kind"] != "count" for t in operator.get("/api/home").json()["tasks"])
    loc = db.scalar(select(Stock).where(Stock.on_hand > 0)).location
    r = operator.post("/api/counts", json={"location_id": loc.id, "product_id": db.scalar(select(Stock.product_id).where(Stock.location_id == loc.id))})
    assert r.status_code == 201
    assert operator.get("/api/counts?status=open").json()["summary"]["open"] == 0  # a requested count is done at once too


def test_cameras_are_on_by_default_for_a_new_system():
    from wms.services.counting import DEFAULT_SETTINGS

    assert DEFAULT_SETTINGS["auto_count"] is True
