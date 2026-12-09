"""Lots and expiry dates: receiving, FEFO picking, losses, transfers, expired stock, write-offs."""

from datetime import timedelta

from sqlalchemy import func, select

from wms.db import utcnow
from wms.models import Location, Product, Stock, StockLot, StockMovement, Warehouse
from wms.services import counting, inventory, purchasing

from .test_operations import assert_ledger_matches_stock
from .test_receiving_returns import ordered_po

TODAY = utcnow().date()


def site(db, code="SOUTH"):
    return db.scalar(select(Warehouse).where(Warehouse.code == code))


def tracked(db, pid=3):
    p = db.get(Product, pid)
    p.track_expiry = True
    db.commit()
    return p


def empty_bin(db, wh):
    used = {l for (l,) in db.execute(select(Stock.location_id).where(Stock.on_hand > 0))}
    return next(l for l in db.scalars(select(Location).where(Location.warehouse_id == wh.id).order_by(Location.code))
                if l.id not in used)


def receive_lot(db, pid, qty, code, expiry, loc):
    po = ordered_po(db, [(pid, qty)], site=db.get(Warehouse, loc.warehouse_id).code)
    purchasing.receive(db, po, {po.lines[0].id: qty}, user=None, location=loc, lots={po.lines[0].id: (code, expiry)})
    db.commit()
    return inventory.stock_row(db, loc.id, pid)


def lot(db, loc, code):
    return db.scalar(select(StockLot).where(StockLot.location_id == loc.id, StockLot.lot_code == code))


def assert_lots_fit(db):
    """Lots in a bin never add up to more than the bin holds."""
    for s in db.scalars(select(Stock)):
        in_lots = db.scalar(select(func.coalesce(func.sum(StockLot.qty), 0)).where(
            StockLot.location_id == s.location_id, StockLot.product_id == s.product_id)) or 0
        assert in_lots <= s.on_hand, (s.location_id, s.product_id, in_lots, s.on_hand)


# --- receiving ---------------------------------------------------------------------------------
def test_tracked_products_need_an_expiry_date_when_received(operator, db_session):
    db = db_session
    tracked(db)
    po = ordered_po(db, [(3, 10)])
    line = po.lines[0].id
    r = operator.post(f"/api/purchase-orders/{po.id}/receive", json={"lines": {str(line): 10}})
    assert r.status_code == 409 and "expiry" in r.json()["detail"]
    past = (TODAY - timedelta(days=1)).isoformat()
    r = operator.post(f"/api/purchase-orders/{po.id}/receive",
                      json={"lines": {str(line): 10}, "lots": {str(line): {"lot_code": "B1", "expiry_date": past}}})
    assert r.status_code == 409 and "already passed" in r.json()["detail"]

    exp = (TODAY + timedelta(days=90)).isoformat()
    r = operator.post(f"/api/purchase-orders/{po.id}/receive",
                      json={"lines": {str(line): 10}, "lots": {str(line): {"lot_code": "B-77", "expiry_date": exp}}})
    assert r.status_code == 200, r.text
    assert all(p["lot"] == "B-77" and p["expiry"] == exp for p in r.json()["put_away"])
    lots = list(db.scalars(select(StockLot).where(StockLot.lot_code == "B-77")))
    assert sum(l.qty for l in lots) == 10 and all(l.expiry_date.isoformat() == exp for l in lots)
    moves = list(db.scalars(select(StockMovement).where(StockMovement.reference == po.number)))
    assert moves and all(m.lot_id for m in moves)
    assert_ledger_matches_stock(db)


def test_untracked_products_are_unchanged(operator, db_session):
    db = db_session
    po = ordered_po(db, [(4, 5)])
    r = operator.post(f"/api/purchase-orders/{po.id}/receive", json={"lines": {str(po.lines[0].id): 5}})
    assert r.status_code == 200 and r.json()["put_away"][0]["lot"] is None
    assert db.scalar(select(func.count()).select_from(StockLot)) == 0


def test_lot_code_defaults_to_po_number(db_session):
    db = db_session
    tracked(db)
    po = ordered_po(db, [(3, 4)])
    purchasing.receive(db, po, None, user=None, lots={po.lines[0].id: ("", TODAY + timedelta(days=30))})
    db.commit()
    assert db.scalar(select(StockLot).where(StockLot.lot_code == po.number)).qty == 4


# --- moving stock --------------------------------------------------------------------------------
def test_picks_take_the_soonest_expiring_lot_first(db_session):
    db = db_session
    tracked(db)
    loc = empty_bin(db, site(db))
    receive_lot(db, 3, 10, "LATE", TODAY + timedelta(days=200), loc)
    stock = receive_lot(db, 3, 10, "EARLY", TODAY + timedelta(days=20), loc)
    stock.on_hand -= 12
    inventory.record_movement(db, stock, -12, "pick", actor="test", reference="ORD-TEST")
    db.commit()
    assert lot(db, loc, "EARLY").qty == 0 and lot(db, loc, "LATE").qty == 8
    picked = db.execute(select(StockLot.lot_code, StockMovement.delta).join(StockLot, StockMovement.lot_id == StockLot.id)
                        .where(StockMovement.reference == "ORD-TEST")).all()
    assert sorted(picked) == [("EARLY", -10), ("LATE", -2)]
    assert_ledger_matches_stock(db)
    assert_lots_fit(db)


def test_losses_come_from_units_without_a_lot_first(db_session):
    db = db_session
    tracked(db)
    loc = empty_bin(db, site(db))
    stock = receive_lot(db, 3, 6, "L1", TODAY + timedelta(days=60), loc)
    stock.on_hand += 4  # found 4 more on a count: no lot known
    inventory.record_movement(db, stock, 4, "count", actor="test", reason="found")
    db.commit()
    counting.apply_count(db, stock, 3, kind="count", actor="test", reason="lost")  # 7 missing
    db.commit()
    assert lot(db, loc, "L1").qty == 3 and stock.on_hand == 3
    assert_ledger_matches_stock(db)
    assert_lots_fit(db)


def test_transfers_move_the_lots_with_the_units(db_session):
    db = db_session
    tracked(db)
    wh = site(db)
    src = empty_bin(db, wh)
    receive_lot(db, 3, 5, "A", TODAY + timedelta(days=10), src)
    receive_lot(db, 3, 5, "B", TODAY + timedelta(days=50), src)
    dst = empty_bin(db, wh)
    inventory.transfer(db, db.get(Product, 3), src, dst, 7, actor="test")
    db.commit()
    assert (lot(db, src, "A").qty, lot(db, src, "B").qty) == (0, 3)
    assert (lot(db, dst, "A").qty, lot(db, dst, "B").qty) == (5, 2)
    assert lot(db, dst, "A").expiry_date == TODAY + timedelta(days=10)
    assert_ledger_matches_stock(db)
    assert_lots_fit(db)


def test_orders_reserve_the_oldest_bin_first(db_session):
    db = db_session
    tracked(db)
    wh = site(db)
    fresh, old = empty_bin(db, wh), None
    receive_lot(db, 3, 30, "FRESH", TODAY + timedelta(days=300), fresh)
    old = empty_bin(db, wh)
    receive_lot(db, 3, 5, "OLD", TODAY + timedelta(days=5), old)
    picks = inventory.reserve(db, wh.id, 3, 3)
    assert picks[0][0].location_id == old.id


# --- expired stock ---------------------------------------------------------------------------------
def expire(db, loc, code, days=2):
    l = lot(db, loc, code)
    l.expiry_date = TODAY - timedelta(days=days)
    db.commit()
    return l


def test_expired_units_are_never_promised(db_session):
    db = db_session
    tracked(db)
    wh = site(db)
    loc = empty_bin(db, wh)
    receive_lot(db, 3, 8, "X", TODAY + timedelta(days=40), loc)
    before = inventory.available_by_warehouse(db, [3])[wh.id][3]
    expire(db, loc, "X")
    assert inventory.available_by_warehouse(db, [3])[wh.id][3] == before - 8
    picks = inventory.reserve(db, wh.id, 3, 1)
    assert all(s.location_id != loc.id for s, _ in picks)


def test_write_off_expired_lots(manager, operator, db_session):
    db = db_session
    tracked(db)
    wh = site(db)
    loc = empty_bin(db, wh)
    receive_lot(db, 3, 6, "OLD", TODAY + timedelta(days=40), loc)
    receive_lot(db, 3, 4, "NEW", TODAY + timedelta(days=90), loc)
    old = expire(db, loc, "OLD")
    new = lot(db, loc, "NEW")

    assert operator.post("/api/lots/write-off", json={"lot_ids": [old.id]}).status_code == 403
    r = manager.post("/api/lots/write-off", json={"lot_ids": [new.id]})
    assert r.status_code == 409 and "not expired" in r.json()["detail"]

    shrink_before = manager.get("/api/reports/shrink?days=7").json()["summary"]["lost_units"]
    r = manager.post("/api/lots/write-off", json={"lot_ids": [old.id]})
    assert r.status_code == 200 and r.json()["units"] == 6
    db.expire_all()
    assert lot(db, loc, "OLD").qty == 0 and inventory.stock_row(db, loc.id, 3).on_hand == 4
    m = db.scalar(select(StockMovement).where(StockMovement.lot_id == old.id, StockMovement.reason == "expired"))
    assert m.delta == -6
    shrink = manager.get("/api/reports/shrink?days=7").json()
    assert shrink["summary"]["lost_units"] - shrink_before == 6
    assert any(x["reason"] == "expired" for x in shrink["by_reason"])
    assert_ledger_matches_stock(db)
    assert_lots_fit(db)


# --- API --------------------------------------------------------------------------------------------
def test_lots_list_summary_alerts_and_ledger(manager, viewer, db_session):
    db = db_session
    assert manager.patch("/api/products/3", json={"track_expiry": True}).json()["track_expiry"] is True
    wh = site(db)
    a, b = empty_bin(db, wh), None
    receive_lot(db, 3, 5, "SOON", TODAY + timedelta(days=10), a)
    b = empty_bin(db, wh)
    receive_lot(db, 3, 7, "GONE", TODAY + timedelta(days=60), b)
    expire(db, b, "GONE")

    r = viewer.get("/api/lots").json()
    assert r["summary"]["expired"]["units"] == 7 and r["summary"]["soon"]["units"] == 5
    assert r["tracked_products"] == 1 and r["units_without_lot"] > 0  # the stock that was there before tracking
    assert [i["lot_code"] for i in r["items"]][:2] == ["GONE", "SOON"]
    assert [i["lot_code"] for i in viewer.get("/api/lots?status=expired").json()["items"]] == ["GONE"]
    assert viewer.get("/api/lots?q=soon").json()["items"][0]["days_left"] == 10

    kinds = {a["kind"] for a in viewer.get("/api/inventory/alerts").json()["alerts"]}
    assert {"expired", "expiring"} <= kinds

    moves = viewer.get("/api/inventory/movements?q=SOON").json()
    assert moves and moves[0]["lot"] == "SOON" and moves[0]["expiry_date"]
