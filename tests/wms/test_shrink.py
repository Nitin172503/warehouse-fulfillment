"""Shrink report: lost and found stock by reason, site and product; write-offs; CSV."""

from sqlalchemy import select

from wms.models import Product, Stock, Warehouse
from wms.services import counting, purchasing, returns

from .test_receiving_returns import ordered_po, shipped_order


def bin_of(db, product_id, site):
    wid = db.scalar(select(Warehouse.id).where(Warehouse.code == site))
    return next(s for s in db.scalars(select(Stock).where(Stock.product_id == product_id, Stock.on_hand >= 5))
                if s.location.warehouse_id == wid)


def correct(db, stock, delta, reason):
    counting.apply_count(db, stock, stock.on_hand + delta, kind="count", actor="test", reason=reason)
    db.commit()


def test_shrink_adds_up_losses_and_finds(manager, db_session):
    db = db_session
    p1, p2 = db.get(Product, 1), db.get(Product, 2)
    before = manager.get("/api/reports/shrink?days=7").json()["summary"]
    correct(db, bin_of(db, 1, "NORTH"), -4, "damaged")
    correct(db, bin_of(db, 1, "SOUTH"), -1, "lost")
    correct(db, bin_of(db, 2, "NORTH"), +3, "found")

    r = manager.get("/api/reports/shrink?days=7").json()
    s = r["summary"]
    assert s["lost_units"] - before["lost_units"] == 5 and s["found_units"] - before["found_units"] == 3
    assert round(s["lost_value"] - before["lost_value"], 2) == round(5 * p1.unit_cost, 2)
    assert round(s["found_value"] - before["found_value"], 2) == round(3 * p2.unit_cost, 2)
    assert s["shrink_pct"] is not None and s["stock_value"] > 0

    reasons = {x["reason"]: x for x in r["by_reason"]}
    assert reasons["damaged"]["lost_units"] >= 4 and reasons["damaged"]["label"] == "Damaged"
    assert reasons["found"]["found_units"] >= 3
    assert sum(x["lost_units"] for x in r["by_site"]) == s["lost_units"]
    assert r["products"][0]["sku"] == p1.sku and r["products"][0]["main_reason"] == "Damaged"
    assert r["largest_losses"][0]["units"] == 4 and r["largest_losses"][0]["warehouse"] == "NORTH"
    assert len(r["trend"]) == 7 and round(sum(d["lost_value"] for d in r["trend"]), 2) == s["lost_value"]

    north = db.scalar(select(Warehouse.id).where(Warehouse.code == "NORTH"))
    rn = manager.get(f"/api/reports/shrink?days=7&warehouse_id={north}").json()
    assert rn["summary"]["lost_units"] - before["lost_units"] <= 4 and [x["warehouse"] for x in rn["by_site"]] == ["NORTH"]


def test_ordinary_stock_flow_is_not_shrink(manager, db_session):
    """Receiving and transfers move stock but aren't losses."""
    db = db_session
    before = manager.get("/api/reports/shrink?days=7").json()["summary"]
    po = ordered_po(db, [(3, 10)])
    purchasing.receive(db, po, {po.lines[0].id: 10}, user=None)
    db.commit()
    after = manager.get("/api/reports/shrink?days=7").json()["summary"]
    assert (after["lost_units"], after["found_units"]) == (before["lost_units"], before["found_units"])


def test_write_offs_count_damaged_deliveries_and_scrapped_returns(viewer, db_session):
    db = db_session
    cost3 = db.get(Product, 3).unit_cost
    po = ordered_po(db, [(3, 10)])
    purchasing.receive(db, po, {po.lines[0].id: 8}, damaged={po.lines[0].id: 2}, user=None)
    order = shipped_order(db, [(1, 2)])
    ret = returns.create(db, order, [(1, 2)], reason="damaged", note=None, user=None)
    returns.receive(db, ret, {ret.lines[0].id: (0, 2)}, user=None)
    db.commit()
    w = viewer.get("/api/reports/shrink?days=7").json()["written_off"]
    assert w["damaged_on_delivery"]["units"] >= 2 and w["damaged_on_delivery"]["value"] >= round(2 * cost3, 2)
    assert w["scrapped_returns"]["units"] >= 2


def test_shrink_csv_downloads(viewer):
    for what in ("reasons", "sites", "products", "losses", "trend"):
        res = viewer.get(f"/api/reports/shrink/export?days=30&what={what}")
        assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv"), what
    assert viewer.get("/api/reports/shrink?days=3").status_code == 422
    assert viewer.get("/api/reports/shrink/export?what=nope").status_code == 422
