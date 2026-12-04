"""Customers: records, order history, ordering by customer, permissions."""


def test_create_customer_and_order_for_them(operator, viewer):
    r = operator.post("/api/customers", json={"name": "Acme Retail", "email": "buyer@acme-retail.com", "address": "1 Dock Rd",
                                              "city": "Springfield", "postcode": "12345", "x": 20, "y": 80})
    assert r.status_code == 201
    cid = r.json()["id"]
    assert operator.post("/api/customers", json={"name": "acme retail"}).status_code == 409  # same name
    o = operator.post("/api/orders", json={"customer_id": cid, "lines": [{"product_id": 1, "qty": 2}]})
    assert o.status_code == 201 and o.json()["customer_id"] == cid and o.json()["destination"] == {"x": 20, "y": 80}
    d = viewer.get(f"/api/customers/{cid}").json()
    assert d["orders"] == 1 and d["units"] == 2 and d["order_history"][0]["number"] == o.json()["number"]
    assert viewer.post("/api/customers", json={"name": "Nope"}).status_code == 403


def test_orders_by_name_reuse_the_customer(operator):
    a = operator.post("/api/orders", json={"customer": "Bolt Co", "destination": {"x": 5, "y": 5}, "lines": [{"product_id": 1, "qty": 1}]}).json()
    b = operator.post("/api/orders", json={"customer": "bolt co ", "destination": {"x": 6, "y": 6}, "lines": [{"product_id": 2, "qty": 1}]}).json()
    assert a["customer_id"] == b["customer_id"]
    found = operator.get("/api/customers?q=bolt").json()
    assert len(found) == 1 and found[0]["orders"] == 2
    assert operator.post("/api/orders", json={"lines": [{"product_id": 1, "qty": 1}]}).status_code == 422


def test_update_customer(operator):
    cid = operator.post("/api/customers", json={"name": "Cedar Shop"}).json()["id"]
    r = operator.patch(f"/api/customers/{cid}", json={"phone": "555-0100", "city": "Lakeside"})
    assert r.json()["phone"] == "555-0100" and r.json()["city"] == "Lakeside"
