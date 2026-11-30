"""Renaming roles (display only) and renaming people."""

from fastapi.testclient import TestClient

from wms.models import User
from wms.security import hash_password


def owner_client(app, db):
    db.add(User(email="owner@acme-corp.com", name="Owner", role="admin", password_hash=hash_password("owner-password-1")))
    db.commit()
    c = TestClient(app)
    c.__enter__()
    assert c.post("/api/auth/login", json={"email": "owner@acme-corp.com", "password": "owner-password-1"}).status_code == 200
    return c


def test_admin_renames_roles_everyone_sees_them(app, db_session, operator):
    owner = owner_client(app, db_session)
    r = owner.patch("/api/settings/roles", json={"operator": "Picker", "admin": "Owner"})
    assert r.status_code == 200 and r.json() == {"admin": "Owner", "manager": "Manager", "operator": "Picker", "viewer": "Viewer"}
    assert operator.get("/api/auth/config").json()["role_labels"]["operator"] == "Picker"
    # permissions are unchanged, and messages use the new names
    r = operator.post("/api/forecast/run", json={})
    assert r.status_code == 403 and "Manager role" in r.json()["detail"]
    r = operator.get("/api/users")
    assert r.status_code == 403 and "Owner role" in r.json()["detail"]
    # an empty name restores the default
    assert owner.patch("/api/settings/roles", json={"operator": ""}).json()["operator"] == "Operator"


def test_role_names_must_differ_and_only_real_admins_rename(app, db_session, manager, admin):
    owner = owner_client(app, db_session)
    r = owner.patch("/api/settings/roles", json={"viewer": "manager"})
    assert r.status_code == 409 and "different" in r.json()["detail"]
    assert manager.patch("/api/settings/roles", json={"viewer": "Guest"}).status_code == 403
    assert admin.patch("/api/settings/roles", json={"viewer": "Guest"}).status_code == 403  # shared demo admin


def test_people_rename(app, db_session, admin):
    owner = owner_client(app, db_session)
    assert owner.patch("/api/auth/me", json={"name": "Nina Owner"}).json()["user"]["name"] == "Nina Owner"
    assert admin.patch("/api/auth/me", json={"name": "Hacked"}).status_code == 403  # demo accounts are shared
    uid = next(u["id"] for u in owner.get("/api/users").json() if u["email"] == "operator@example.com")
    assert owner.patch(f"/api/users/{uid}", json={"name": "Oli Picker"}).json()["name"] == "Oli Picker"
