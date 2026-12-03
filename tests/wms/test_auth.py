from wms.security import LoginThrottle

from .conftest import login


def test_requires_sign_in(client):
    assert client.get("/api/orders").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/config").json()["demo"] is True


def test_wrong_password_and_me_and_logout(client):
    assert client.post("/api/auth/login", json={"email": "manager@example.com", "password": "nope"}).status_code == 401
    login(client, "manager")
    assert client.get("/api/auth/me").json()["user"]["role"] == "manager"
    client.post("/api/auth/logout", json={})
    assert client.get("/api/auth/me").status_code == 401


def test_bearer_token_for_devices(manager, app):
    from fastapi.testclient import TestClient

    token = manager.post("/api/auth/token", json={}).json()["access_token"]
    with TestClient(app) as device:
        assert device.get("/api/products", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_roles_are_enforced(viewer, operator, manager):
    order = {"customer": "x", "destination": {"x": 1, "y": 1}, "lines": [{"product_id": 1, "qty": 1}]}
    assert viewer.post("/api/orders", json=order).status_code == 403
    assert operator.post("/api/orders", json=order).status_code == 201
    assert operator.post("/api/forecast/run", json={}).status_code == 403
    assert manager.get("/api/users").status_code == 403


def test_cookie_requests_must_be_json(manager):
    """Cross-site forms can't send JSON, so this blocks CSRF with the session cookie."""
    assert manager.post("/api/orders", data={"customer": "x"}).status_code == 415


def test_admin_manages_users(admin):
    r = admin.post("/api/users", json={"email": "new@example.com", "name": "New", "role": "operator", "password": "long-enough-1"})
    assert r.status_code == 201
    assert admin.post("/api/users", json={"email": "new@example.com", "name": "Dup", "role": "viewer",
                                          "password": "long-enough-1"}).status_code == 409
    me = admin.get("/api/auth/me").json()["user"]
    assert admin.patch(f"/api/users/{me['id']}", json={"role": "viewer"}).status_code == 400
    uid = r.json()["id"]
    assert admin.patch(f"/api/users/{uid}", json={"is_active": False}).json()["is_active"] is False
    r = admin.post("/api/auth/login", json={"email": "new@example.com", "password": "long-enough-1"})
    assert r.status_code == 403 and "deactivated" in r.json()["detail"]


def test_login_throttle():
    t = LoginThrottle(limit=2, window=60)
    t.fail("k"), t.fail("k")
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        t.check("k")
    t.reset("k")
    t.check("k")


def test_admin_created_from_settings(db_session, monkeypatch):
    from sqlalchemy import select

    from wms.config import Settings
    from wms.main import ensure_admin
    from wms.models import User

    ensure_admin(Settings(admin_email="Owner@Acme-Corp.com", admin_password="short"))
    assert db_session.scalar(select(User).where(User.email == "owner@acme-corp.com")) is None
    ensure_admin(Settings(admin_email="Owner@Acme-Corp.com", admin_password="a-long-enough-password", admin_name="Owner"))
    ensure_admin(Settings(admin_email="owner@acme-corp.com", admin_password="another-long-password"))  # no-op
    owner = db_session.scalar(select(User).where(User.email == "owner@acme-corp.com"))
    assert owner.role == "admin" and owner.name == "Owner"


def test_demo_admin_cannot_touch_real_accounts(admin, db_session):
    from wms.models import User
    from wms.security import hash_password

    real = User(email="owner@acme-corp.com", name="Owner", role="admin", password_hash=hash_password("x" * 12))
    db_session.add(real)
    db_session.commit()
    r = admin.patch(f"/api/users/{real.id}", json={"password": "hijacked-password"})
    assert r.status_code == 403
    r = admin.post("/api/users", json={"email": "new@acme-corp.com", "name": "N", "role": "admin", "password": "y" * 12})
    assert r.status_code == 403


def test_demo_accounts_disabled_when_demo_mode_is_off(client, db_session):
    from sqlalchemy import select

    from wms.config import Settings
    from wms.main import retire_demo_accounts
    from wms.models import User

    signed_in = client.post("/api/auth/login", json={"email": "operator@example.com", "password": "warehouse-demo"})
    assert signed_in.status_code == 200
    assert retire_demo_accounts(Settings(demo=False)) == 4
    db_session.expire_all()
    assert not any(u.is_active for u in db_session.scalars(select(User).where(User.email.like("%@example.com"))))
    assert client.get("/api/auth/me").status_code == 401  # existing session ended
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "warehouse-demo"})
    assert r.status_code == 403
    assert retire_demo_accounts(Settings(demo=False)) == 0  # nothing left to do on the next start
    assert retire_demo_accounts(Settings(demo=True)) == 4  # demo mode back on: usable again
