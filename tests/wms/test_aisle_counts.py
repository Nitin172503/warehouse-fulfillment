"""Counting a whole aisle: every stocked bin in it goes on today's list, once."""

from sqlalchemy import select

from wms.models import AuditEntry, Location, Stock, StockCount, Warehouse
from wms.services import counting


def setup_manual(db):
    """Cameras off, so tasks stay open and we can see them."""
    counting.update_settings(db, {"auto_count": False}, None)
    db.commit()


def site(db, code="NORTH"):
    return db.scalar(select(Warehouse).where(Warehouse.code == code))


def stocked_pairs(db, wh, aisle):
    return {(loc.id, s.product_id) for s, loc in db.execute(
        select(Stock, Location).join(Location, Stock.location_id == Location.id)
        .where(Location.warehouse_id == wh.id, (Stock.on_hand > 0) | (Stock.reserved > 0)))
        if counting.aisle_of(loc.code) == aisle}


def test_aisle_codes():
    assert counting.aisle_of("D1-06") == "D" and counting.aisle_of("AB2-01") == "AB"


def test_lists_aisles_with_bins_and_slots(viewer, db_session):
    wh = site(db_session)
    r = viewer.get(f"/api/counts/aisles?warehouse_id={wh.id}").json()
    assert r["warehouse"] == "NORTH" and [a["aisle"] for a in r["aisles"]] == sorted(a["aisle"] for a in r["aisles"])
    assert sum(a["bins"] for a in r["aisles"]) == len(wh.locations)
    a = r["aisles"][0]
    assert a["slots"] == len(stocked_pairs(db_session, wh, a["aisle"]))


def test_counting_an_aisle_adds_every_stocked_bin_once(manager, db_session):
    db = db_session
    setup_manual(db)
    wh = site(db)
    aisle = next(a["aisle"] for a in counting.aisles(db, wh) if a["slots"] >= 2)
    pairs = stocked_pairs(db, wh, aisle)
    # one bin is already waiting to be counted
    first = next(iter(pairs))
    db.add(StockCount(warehouse_id=wh.id, location_id=first[0], product_id=first[1], source="manual", status="open"))
    db.commit()

    r = manager.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": [aisle.lower()]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == len(pairs) - 1 and body["already_open"] == 1 and body["aisles"] == [aisle]
    open_tasks = db.execute(select(StockCount.location_id, StockCount.product_id, StockCount.source)
                            .where(StockCount.status == "open", StockCount.warehouse_id == wh.id)).all()
    assert {(l, p) for l, p, _ in open_tasks} >= pairs
    assert sum(1 for l, p, s in open_tasks if s == "aisle") == len(pairs) - 1
    assert db.scalar(select(AuditEntry).where(AuditEntry.action == "count.aisle")) is not None

    again = manager.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": [aisle]}).json()
    assert again["created"] == 0 and again["already_open"] == len(pairs)


def test_cameras_count_the_aisle_straight_away_when_on(manager, db_session):
    db = db_session
    counting.update_settings(db, {"auto_count": True}, None)
    db.commit()
    wh = site(db, "SOUTH")
    aisle = counting.aisles(db, wh)[0]["aisle"]
    body = manager.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": [aisle]}).json()
    assert body["created"] > 0 and body["counted_by_camera"] >= body["created"]
    assert not db.scalar(select(StockCount).where(StockCount.source == "aisle", StockCount.status == "open"))


def test_aisle_count_rules(manager, operator, db_session):
    wh = site(db_session)
    assert operator.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": ["A"]}).status_code == 403
    assert manager.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": ["ZZ"]}).status_code == 409
    assert manager.post("/api/counts/aisle", json={"warehouse_id": wh.id, "aisles": []}).status_code == 422
    assert manager.post("/api/counts/aisle", json={"warehouse_id": 999, "aisles": ["A"]}).status_code == 404
