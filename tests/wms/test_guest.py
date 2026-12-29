"""Guest access: off by default, read-only, and never shows who the customers, staff or suppliers are."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from wms import audit, guest
from wms.models import (Customer, Order, PurchaseOrder, ReturnOrder, StockCount, StockMovement, SystemSetting,
                        User)
from wms.realtime import Hub
from wms.security import hash_password

SECRET = "Zzyzx"  # planted in every private field; must never reach a guest


def switch(db, on: bool):
    row = db.get(SystemSetting, guest.AUTH_SETTINGS_KEY)
    if row:
        row.value = {**row.value, "allow_guest": on}
    else:
        db.add(SystemSetting(key=guest.AUTH_SETTINGS_KEY, value={"allow_guest": on}))
    db.commit()


@pytest.fixture()
def visitor(app, db_session):
    switch(db_session, True)
    with TestClient(app) as c:
        r = c.post("/api/auth/guest", json={})
        assert r.status_code == 200, r.text
        assert r.json()["user"]["guest"] is True and r.json()["user"]["role"] == "viewer"
        yield c


def test_off_by_default_and_admin_can_switch_it(client, app, db_session):
    assert client.get("/api/auth/config").json()["allow_guest"] is False
    assert client.post("/api/auth/guest", json={}).status_code == 403
    switch(db_session, True)
    assert client.get("/api/auth/config").json()["allow_guest"] is True
    assert client.post("/api/auth/guest", json={}).status_code == 200
    assert client.get("/api/orders").status_code == 200
    switch(db_session, False)  # ends visits already under way
    assert client.get("/api/orders").status_code == 401


def test_only_admins_change_the_setting(visitor, manager):
    assert manager.patch("/api/settings/auth", json={"allow_guest": True}).status_code == 403
    assert visitor.patch("/api/settings/auth", json={"allow_guest": True}).status_code == 403


def test_a_real_admin_switches_it_on(app, db_session):
    db_session.add(User(email="boss@corp.com", name="Boss", role="admin", password_hash=hash_password("a-long-test-password")))
    db_session.commit()
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"email": "boss@corp.com", "password": "a-long-test-password"}).status_code == 200
        r = c.patch("/api/settings/auth", json={"allow_guest": True})
        assert r.status_code == 200 and r.json()["allow_guest"] is True and r.json()["allow_signup"] is True
        assert c.post("/api/auth/guest", json={}).status_code == 200


def test_every_other_route_is_closed(visitor, app):
    """Walks all routes, so one added later is closed to guests unless someone lists it on purpose."""
    checked = 0
    paths = app.openapi()["paths"]
    for path, methods in paths.items():
        url = re.sub(r"\{[^}]+\}", "1", path)
        if guest.PUBLIC.fullmatch(url):
            continue
        for method in methods:
            if method == "get" and guest.READABLE.fullmatch(url):
                continue
            r = visitor.request(method.upper(), url, json=None if method == "get" else {})
            assert r.status_code == 403, f"{method} {path} gave {r.status_code}"
            checked += 1
    assert checked > 40
    for path in ("/api/customers", "/api/customers/1", "/api/users", "/api/notifications", "/api/inventory/export",
                 "/api/reports/export", "/api/backup/download", "/api/export/orders", "/api/settings/auth"):
        assert visitor.get(path).status_code == 403, path
    assert visitor.post("/api/auth/logout-everywhere", json={}).status_code == 403
    assert visitor.post("/api/auth/token", json={}).status_code == 403


def test_a_guest_token_in_a_header_is_held_to_the_same_rules(visitor, operator, app):
    place_order(operator)
    token = visitor.cookies["wms_session"]
    with TestClient(app) as c:
        h = {"Authorization": f"Bearer {token}"}
        assert c.get("/api/orders", headers=h).json()["items"][0]["customer"] == guest.HIDDEN_CUSTOMER
        assert c.get("/api/customers", headers=h).status_code == 403
        assert c.post("/api/orders/ship-ready", headers=h, json={}).status_code == 403


def place_order(c: TestClient, customer: str = "Acme") -> dict:
    product = c.get("/api/products").json()[0]
    r = c.post("/api/orders", json={"customer": customer, "destination": {"x": 1, "y": 1},
                                    "lines": [{"product_id": product["id"], "qty": 1}]})
    assert r.status_code == 201, r.text
    return r.json()


def plant(db) -> dict:
    """Put SECRET into every name, contact and free-text field a guest might come across."""
    who = db.scalar(select(User).where(User.email == "manager@example.com"))
    who.name = f"{SECRET} Person"
    db.execute(update(Customer).values(name=Customer.name + SECRET, email=f"{SECRET}@mail.test", phone=SECRET, address=SECRET))
    db.execute(update(Order).values(customer=Order.customer + SECRET))
    db.execute(update(PurchaseOrder).values(supplier=SECRET, reason=SECRET))
    db.execute(update(ReturnOrder).values(customer=SECRET, note=SECRET))
    db.execute(update(StockMovement).values(actor=f"user:{SECRET}@mail.test", note=SECRET))
    db.execute(update(StockCount).values(note=SECRET, decision_note=SECRET, counted_by_id=who.id, decided_by_id=who.id,
                                         priority_reason=f"Requested by {SECRET} Person"))
    order = db.scalar(select(Order).order_by(Order.id))
    for action, entity, eid in (("order.create", "order", order.number), ("count.reject", "location", "A-01-01"),
                                ("po.approve", "purchase_order", "PO-00001"), ("customer.update", "customer", SECRET),
                                ("user.create", "user", f"{SECRET}@mail.test"), ("something.new", "order", order.number)):
        audit.record(db, action, entity, eid, f"{SECRET} did this", actor=f"user:{SECRET}@mail.test", level="warning", note=SECRET)
    db.commit()
    return {"order": order.id}


def test_no_private_detail_reaches_a_guest(visitor, operator, manager, db_session):
    product = operator.get("/api/products").json()[0]
    site = operator.get("/api/warehouses").json()[0]
    place_order(operator)
    manager.post("/api/purchase-orders", json={"warehouse_id": site["id"], "lines": [{"product_id": product["id"], "qty": 5}]})
    b = operator.get(f"/api/inventory/bins?product_id={product['id']}").json()[0]
    assert operator.post("/api/counts", json={"location_id": b["location_id"], "product_id": product["id"]}).status_code == 201
    assert operator.post("/api/inventory/adjust", json={"location_id": b["location_id"], "product_id": product["id"],
                                                        "counted": b["on_hand"] - 1, "reason": "damaged", "note": "x"}).status_code == 200
    ids = plant(db_session)

    urls = ["/api/auth/me", "/api/home", "/api/dashboard", "/api/activity?limit=500", "/api/search?q=o", "/api/orders?limit=200",
            f"/api/orders/{ids['order']}", "/api/allocations", "/api/returns", "/api/products", f"/api/products/{product['id']}/detail",
            "/api/inventory", "/api/inventory/alerts", "/api/inventory/bins", f"/api/inventory/lookup?code={product['sku']}",
            "/api/inventory/movements?limit=500", f"/api/locations?warehouse_id={site['id']}", "/api/lots", "/api/counts?limit=500",
            f"/api/counts/aisles?warehouse_id={site['id']}", "/api/settings/inventory", "/api/vision/observations", "/api/warehouses",
            f"/api/warehouses/{site['id']}/floor", "/api/purchase-orders", "/api/forecast/suggestions", f"/api/forecast/{product['id']}",
            "/api/reports", "/api/reports/shrink"]
    leaky = 0
    for url in urls:
        r = visitor.get(url)
        assert r.status_code == 200, f"{url}: {r.text[:200]}"
        assert SECRET.lower() not in r.text.lower(), f"{url} shows a private detail"
        assert "@" not in r.text, f"{url} shows an email address"
        leaky += SECRET in manager.get(url).text
    assert leaky >= 7  # the planted details really are there for people with an account

    orders = visitor.get("/api/orders").json()["items"]
    assert {o["customer"] for o in orders} == {guest.HIDDEN_CUSTOMER}
    assert all(o["customer_id"] is None and o["destination"] is None for o in orders)
    assert orders[0]["number"] and orders[0]["items"]  # the rest is still useful


def test_search_does_not_confirm_a_hidden_name(visitor, manager, db_session):
    place_order(manager)
    plant(db_session)
    for url, rows in ((f"/api/orders?q={SECRET}", lambda d: d["items"]), (f"/api/returns?q={SECRET}", lambda d: d["items"]),
                      (f"/api/search?q={SECRET}", lambda d: d["orders"]), (f"/api/activity?q={SECRET}", lambda d: d),
                      (f"/api/inventory/movements?q={SECRET}", lambda d: d)):
        assert rows(visitor.get(url).json()) == [], url
    assert manager.get(f"/api/orders?q={SECRET}").json()["items"]
    everything = visitor.get("/api/inventory/movements").json()
    assert visitor.get("/api/inventory/movements?actor=nobody-at-all").json() == everything  # filter ignored, not answered


def test_a_guest_can_still_sign_in_and_leaves_no_trace(visitor, db_session):
    assert visitor.get("/api/auth/me").json()["user"]["name"] == "Guest"
    assert db_session.scalar(select(User).where(User.name == "Guest")) is None
    r = visitor.post("/api/auth/login", json={"email": "viewer@example.com", "password": guest_password()})
    assert r.status_code == 200 and r.json()["user"]["guest"] is False
    assert visitor.get("/api/customers").status_code == 200


def guest_password() -> str:
    from wms.services.seed import DEMO_PASSWORD
    return DEMO_PASSWORD


def test_live_updates_tell_guests_only_what_kind_of_thing_changed(visitor):
    import asyncio

    class Socket:
        def __init__(self): self.got = []
        async def accept(self): pass
        async def send_text(self, m): self.got.append(m)

    async def run():
        hub, member, guest_ws = Hub(), Socket(), Socket()
        hub.bind(asyncio.get_running_loop())
        await hub.connect(member)
        await hub.connect(guest_ws, guest=True)
        hub.publish([{"type": "activity", "action": "customer.create"}])
        await asyncio.sleep(0.05)
        hub.disconnect(guest_ws)
        assert not hub.guests
        return member.got, guest_ws.got

    member, seen = asyncio.run(run())
    assert "customer.create" in member[0]
    assert seen == ['{"events": [{"type": "activity"}]}']
    with visitor.websocket_connect("/api/ws"):
        pass
