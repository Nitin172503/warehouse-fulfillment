"""Receiving deliveries (damage, chosen bins, closing short) and customer returns."""

from sqlalchemy import func, select

from wms.models import Location, Order, Stock, StockMovement, Warehouse
from wms.services import fulfillment, picking, purchasing

from .test_operations import assert_ledger_matches_stock


def wh(db, code):
    return db.scalar(select(Warehouse).where(Warehouse.code == code))


def on_hand(db, product_id, warehouse_id=None):
    q = select(func.coalesce(func.sum(Stock.on_hand), 0)).where(Stock.product_id == product_id)
    if warehouse_id:
        q = q.join(Location, Stock.location_id == Location.id).where(Location.warehouse_id == warehouse_id)
    return db.scalar(q)


def ordered_po(db, lines, site="SOUTH"):
    po = purchasing.create_po(db, wh(db, site), lines, user=None)
    purchasing.approve(db, po, None)
    db.commit()
    return po


def shipped_order(db, lines):
    o = fulfillment.create_order(db, customer="Returns Test", dest=(15, 85), lines=lines, user=None)
    db.commit()
    for _ in range(80):
        picking.assign_jobs(db)
        picking.advance_robots(db, None)
        db.commit()
    db.refresh(o)
    assert o.status == "picked"
    fulfillment.ship_order(db, o, user=None)
    db.commit()
    return o


# --- receiving --------------------------------------------------------------------------
def test_damaged_units_are_recorded_but_not_stocked(db_session, operator):
    db = db_session
    po = ordered_po(db, [(3, 20)])
    line = po.lines[0]
    before = on_hand(db, 3)
    r = operator.post(f"/api/purchase-orders/{po.id}/receive",
                      json={"lines": {str(line.id): 17}, "damaged": {str(line.id): 3}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["received_now"] == 17 and body["damaged_now"] == 3 and body["status"] == "received"
    assert body["lines"][0]["damaged_qty"] == 3 and body["lines"][0]["received_qty"] == 17
    assert sum(p["qty"] for p in body["put_away"]) == 17 and all(p["location"] for p in body["put_away"])
    db.expire_all()
    assert on_hand(db, 3) == before + 17
    assert_ledger_matches_stock(db)


def test_cannot_receive_more_than_expected(db_session, operator):
    db = db_session
    po = ordered_po(db, [(3, 10)])
    line = po.lines[0]
    before = on_hand(db, 3)
    r = operator.post(f"/api/purchase-orders/{po.id}/receive", json={"lines": {str(line.id): 8}, "damaged": {str(line.id): 5}})
    assert r.status_code == 409 and "only 10" in r.json()["detail"]
    db.expire_all()
    assert on_hand(db, 3) == before  # nothing was put away


def test_receive_into_a_chosen_bin(db_session, operator):
    db = db_session
    po = ordered_po(db, [(4, 6)])
    south = wh(db, "SOUTH")
    bin_ = db.scalar(select(Location).where(Location.warehouse_id == south.id).order_by(Location.id.desc()))
    r = operator.post(f"/api/purchase-orders/{po.id}/receive", json={"location_id": bin_.id})
    assert r.status_code == 200, r.text
    assert r.json()["put_away"] == [{"sku": po.lines[0].product.sku, "name": po.lines[0].product.name,
                                     "location": bin_.code, "qty": 6, "lot": None, "expiry": None}]
    # a bin at another site is refused
    po2 = ordered_po(db, [(4, 6)])
    other = db.scalar(select(Location).where(Location.warehouse_id != south.id))
    r = operator.post(f"/api/purchase-orders/{po2.id}/receive", json={"location_id": other.id})
    assert r.status_code == 409 and "isn't at SOUTH" in r.json()["detail"]


def test_manager_closes_a_short_delivery(db_session, operator, manager):
    db = db_session
    po = ordered_po(db, [(5, 30)])
    line = po.lines[0]
    assert manager.post(f"/api/purchase-orders/{po.id}/close-short", json={}).status_code == 409  # nothing arrived yet
    assert operator.post(f"/api/purchase-orders/{po.id}/receive", json={"lines": {str(line.id): 12}}).json()["status"] == "ordered"
    assert operator.post(f"/api/purchase-orders/{po.id}/close-short", json={}).status_code == 403
    r = manager.post(f"/api/purchase-orders/{po.id}/close-short", json={"note": "supplier out of stock"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "received" and r.json()["written_off"] == 18
    feed = manager.get("/api/activity").json()
    items = feed["items"] if isinstance(feed, dict) else feed
    assert any("closed short" in a["summary"] and "supplier out of stock" in a["summary"] for a in items)


# --- returns ------------------------------------------------------------------------------
def test_return_restocks_and_scraps(db_session, operator):
    db = db_session
    o = shipped_order(db, [(1, 3), (2, 2)])
    info = operator.get(f"/api/returns/returnable/{o.id}").json()
    assert {l["product_id"]: l["returnable"] for l in info["lines"]} == {1: 3, 2: 2}
    assert info["warehouse"] == "NORTH"

    r = operator.post("/api/returns", json={"order_id": o.id, "reason": "damaged", "note": "box crushed",
                                            "lines": [{"product_id": 1, "qty": 3}]})
    assert r.status_code == 201, r.text
    ret = r.json()
    assert ret["number"].startswith("RT-") and ret["status"] == "open" and ret["warehouse"] == "NORTH"
    # only what's left can go on a second return
    r = operator.post("/api/returns", json={"order_id": o.id, "lines": [{"product_id": 1, "qty": 1}]})
    assert r.status_code == 409 and "only 0" in r.json()["detail"]

    north = wh(db, "NORTH").id
    before = on_hand(db, 1, north)
    line_id = ret["lines"][0]["id"]
    bad = operator.post(f"/api/returns/{ret['id']}/receive", json={"lines": {str(line_id): {"restock": 1, "scrap": 1}}})
    assert bad.status_code == 409 and "add up" in bad.json()["detail"]
    r = operator.post(f"/api/returns/{ret['id']}/receive", json={"lines": {str(line_id): {"restock": 2, "scrap": 1}}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "received" and body["restocked"] == 2 and body["scrapped"] == 1
    assert body["lines"][0]["restocked_qty"] == 2 and body["lines"][0]["scrapped_qty"] == 1
    db.expire_all()
    assert on_hand(db, 1, north) == before + 2
    moves = list(db.scalars(select(StockMovement).where(StockMovement.reference == ret["number"])))
    assert sum(m.delta for m in moves) == 2 and {m.kind for m in moves} == {"return"}
    assert_ledger_matches_stock(db)
    # can't receive twice
    assert operator.post(f"/api/returns/{ret['id']}/receive", json={}).status_code == 409


def test_cancelled_return_frees_the_quantity(db_session, operator, viewer):
    db = db_session
    o = shipped_order(db, [(2, 2)])
    ret = operator.post("/api/returns", json={"order_id": o.id, "lines": [{"product_id": 2, "qty": 2}]}).json()
    assert operator.get(f"/api/returns/returnable/{o.id}").json()["lines"][0]["returnable"] == 0
    assert viewer.post(f"/api/returns/{ret['id']}/cancel", json={}).status_code == 403
    assert operator.post(f"/api/returns/{ret['id']}/cancel", json={}).json()["status"] == "cancelled"
    assert operator.get(f"/api/returns/returnable/{o.id}").json()["lines"][0]["returnable"] == 2
    listing = viewer.get("/api/returns?status=cancelled").json()
    assert [r["number"] for r in listing["items"]] == [ret["number"]] and listing["counts"]["cancelled"] == 1


def test_only_shipped_orders_can_be_returned(db_session, operator):
    db = db_session
    o = fulfillment.create_order(db, customer="Not yet", dest=(15, 85), lines=[(1, 1)], user=None)
    db.commit()
    r = operator.post("/api/returns", json={"order_id": o.id, "lines": [{"product_id": 1, "qty": 1}]})
    assert r.status_code == 409 and "hasn't shipped" in r.json()["detail"]
    assert operator.get(f"/api/returns/returnable/{o.id}").json()["lines"] == []
    assert db.get(Order, o.id).status != "shipped"
