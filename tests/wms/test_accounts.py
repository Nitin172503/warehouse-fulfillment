"""Admin sign-in, sign-up requests, invitations, password resets and session revocation."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from wms.models import User
from wms.security import hash_password


def token_of(url: str) -> str:
    return re.search(r"/(?:invite|reset)/([^/?#]+)$", url).group(1)


def add_real_admin(db, email="owner@acme-corp.com", password="owner-password-1"):
    db.add(User(email=email, name="Owner", role="admin", password_hash=hash_password(password)))
    db.commit()
    return email, password


def test_admin_sign_in_only_admits_admins(client):
    r = client.post("/api/auth/login", json={"email": "manager@example.com", "password": "warehouse-demo", "admin": True})
    assert r.status_code == 403 and "administrators" in r.json()["detail"]
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "warehouse-demo", "admin": True})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"


def test_signup_needs_approval(app, db_session):
    with TestClient(app) as anon:
        r = anon.post("/api/auth/signup", json={"name": "Sam", "email": "sam@acme-corp.com", "password": "sam-password-1"})
        assert r.status_code == 202
        again = anon.post("/api/auth/signup", json={"name": "X", "email": "sam@acme-corp.com", "password": "other-password"})
        assert again.json() == r.json()  # doesn't reveal that the email exists
        r = anon.post("/api/auth/login", json={"email": "sam@acme-corp.com", "password": "sam-password-1"})
        assert r.status_code == 403 and "approval" in r.json()["detail"]
        assert anon.post("/api/auth/login", json={"email": "sam@acme-corp.com", "password": "wrong-password"}).status_code == 401
    email, pw = add_real_admin(db_session)
    with TestClient(app) as owner:
        owner.post("/api/auth/login", json={"email": email, "password": pw})
        users = owner.get("/api/users").json()
        sam = next(u for u in users if u["email"] == "sam@acme-corp.com")
        assert sam["status"] == "pending"
        assert owner.get("/api/dashboard").json()["kpis"]["people_waiting"] == 1
        assert owner.post(f"/api/users/{sam['id']}/approve", json={"role": "operator"}).json()["status"] == "active"
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"email": "sam@acme-corp.com", "password": "sam-password-1"})
        assert r.status_code == 200 and r.json()["user"]["role"] == "operator"


def test_decline_removes_request(admin, app):
    with TestClient(app) as anon:
        anon.post("/api/auth/signup", json={"name": "Spam", "email": "spam@acme-corp.com", "password": "spam-password"})
    uid = next(u["id"] for u in admin.get("/api/users").json() if u["email"] == "spam@acme-corp.com")
    assert admin.post(f"/api/users/{uid}/decline", json={}).status_code == 200
    assert all(u["email"] != "spam@acme-corp.com" for u in admin.get("/api/users").json())


def test_signups_can_be_turned_off(app, db_session):
    email, pw = add_real_admin(db_session)
    with TestClient(app) as owner:
        owner.post("/api/auth/login", json={"email": email, "password": pw})
        assert owner.patch("/api/settings/auth", json={"allow_signup": False}).json()["allow_signup"] is False
    with TestClient(app) as anon:
        assert anon.get("/api/auth/config").json()["allow_signup"] is False
        r = anon.post("/api/auth/signup", json={"name": "N", "email": "n@acme-corp.com", "password": "n-password-1"})
        assert r.status_code == 403


def test_invite_link_sets_password_once(admin, app):
    r = admin.post("/api/users", json={"name": "Ivy", "email": "ivy@acme-corp.com", "role": "manager"})
    assert r.status_code == 201 and r.json()["status"] == "invited"
    token = token_of(r.json()["link"]["url"])
    with TestClient(app) as ivy:
        info = ivy.get(f"/api/auth/link?token={token}").json()
        assert info["kind"] == "invite" and info["email"] == "ivy@acme-corp.com"
        r = ivy.post("/api/auth/link", json={"token": token, "password": "ivy-password-1"})
        assert r.status_code == 200 and ivy.get("/api/auth/me").json()["user"]["status"] == "active"
        assert ivy.post("/api/auth/link", json={"token": token, "password": "again-password"}).status_code == 404


def test_forgot_password_and_reset_link_end_old_sessions(app, db_session):
    email, pw = add_real_admin(db_session)
    db_session.add(User(email="rae@acme-corp.com", name="Rae", role="operator", password_hash=hash_password("rae-password-1")))
    db_session.commit()
    with TestClient(app) as rae_old, TestClient(app) as anon, TestClient(app) as owner:
        rae_old.post("/api/auth/login", json={"email": "rae@acme-corp.com", "password": "rae-password-1"})
        assert anon.post("/api/auth/forgot", json={"email": "rae@acme-corp.com"}).status_code == 202
        assert anon.post("/api/auth/forgot", json={"email": "nobody@acme-corp.com"}).status_code == 202
        owner.post("/api/auth/login", json={"email": email, "password": pw})
        rae = next(u for u in owner.get("/api/users").json() if u["email"] == "rae@acme-corp.com")
        assert rae["reset_requested_at"]
        link = owner.post(f"/api/users/{rae['id']}/link", json={}).json()
        assert link["kind"] == "reset"
        first = token_of(link["url"])
        second = token_of(owner.post(f"/api/users/{rae['id']}/link", json={}).json()["url"])
        assert anon.get(f"/api/auth/link?token={first}").status_code == 404  # a newer link replaces the old one
        assert anon.post("/api/auth/link", json={"token": second, "password": "rae-new-password"}).status_code == 200
        assert rae_old.get("/api/auth/me").status_code == 401  # signed out everywhere after the reset
        assert anon.post("/api/auth/login", json={"email": "rae@acme-corp.com", "password": "rae-password-1"}).status_code == 401


def test_sign_out_everywhere_and_change_password(app, db_session):
    email, pw = add_real_admin(db_session)
    with TestClient(app) as a, TestClient(app) as b:
        a.post("/api/auth/login", json={"email": email, "password": pw})
        b.post("/api/auth/login", json={"email": email, "password": pw})
        assert a.post("/api/auth/password", json={"current_password": pw, "new_password": "brand-new-password"}).status_code == 200
        assert a.get("/api/auth/me").status_code == 200  # this browser stays signed in
        assert b.get("/api/auth/me").status_code == 401  # the other one is signed out
        a.post("/api/auth/logout-everywhere", json={})
        assert a.get("/api/auth/me").status_code == 401


def test_demo_admin_limits(admin, db_session):
    email, _ = add_real_admin(db_session)
    owner = db_session.scalar(select(User).where(User.email == email))
    assert admin.post(f"/api/users/{owner.id}/link", json={}).status_code == 403
    assert admin.post(f"/api/users/{owner.id}/sign-out", json={}).status_code == 403
    assert admin.patch("/api/settings/auth", json={"allow_signup": False}).status_code == 403
