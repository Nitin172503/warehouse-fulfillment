"""Reports: numbers line up with the data, CSV downloads work."""

from wms.services import counting

from .test_operations import place, run_robots


def test_report_covers_orders_stock_accuracy_and_top_products(manager, db_session):
    db = db_session
    for _ in range(3):
        place(db, [(1, 2), (2, 1)])
    run_robots(db)
    counting.schedule_cycle_counts(db, per_site=1)
    db.commit()
    r = manager.get("/api/reports?days=7").json()
    assert len(r["stock_value"]) == 7 and r["stock_value"][-1]["value"] == r["summary"]["stock_value"]
    assert r["summary"]["orders"] == 3 and sum(s["orders"] for s in r["sites"]) == 3
    assert r["top_products"][0]["sku"] == "SKU-001" and r["top_products"][0]["units"] == 6
    assert len(r["accuracy"]) == 7


def test_report_csv_downloads(viewer):
    for what in ("summary", "stock_value", "sites", "accuracy", "top_products"):
        res = viewer.get(f"/api/reports/export?days=30&what={what}")
        assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv") and res.text.count("\n") >= 1
    assert viewer.get("/api/reports?days=3").status_code == 422
