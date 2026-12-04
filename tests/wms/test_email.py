"""Email: links and alerts go out when email is set up; nothing breaks when it isn't."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from wms.config import get_settings
from wms.models import SystemSetting, User
from wms.security import hash_password
from wms.services import email, summary


@pytest.fixture()
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(email, "configured", lambda: True)
    monkeypatch.setattr(email, "send", lambda to, subject, text, button=None: sent.append({"to": to, "subject": subject, "button": button}) or True)
    return sent


def owner(db):
    db.add(User(email="owner@acme-corp.com", name="Owner", role="admin", password_hash=hash_password("owner-password-1")))
    db.commit()


def test_without_email_links_are_shown_not_sent(admin):
    r = admin.post("/api/users", json={"name": "Ivy", "email": "ivy@acme-corp.com", "role": "operator"}).json()
    assert r["link"]["url"] and r["link"]["emailed"] is False


def test_invite_is_emailed(admin, outbox):
    r = admin.post("/api/users", json={"name": "Ivy", "email": "ivy@acme-corp.com", "role": "operator"}).json()
    assert r["link"]["emailed"] is True
    assert outbox[-1]["to"] == "ivy@acme-corp.com" and "/invite/" in outbox[-1]["button"][1]


def test_signup_alerts_real_admins_and_forgot_sends_a_reset_link(app, db_session, outbox):
    owner(db_session)
    with TestClient(app) as anon:
        anon.post("/api/auth/signup", json={"name": "Sam", "email": "sam@acme-corp.com", "password": "sam-password-1"})
        assert outbox[-1]["to"] == ["owner@acme-corp.com"] and "Sam" in outbox[-1]["subject"]  # demo admin not emailed
        anon.post("/api/auth/forgot", json={"email": "owner@acme-corp.com"})
        assert outbox[-1]["to"] == "owner@acme-corp.com" and "/reset/" in outbox[-1]["button"][1]


def test_daily_summary_once_a_day(db_session, outbox, monkeypatch):
    from datetime import datetime

    owner(db_session)
    monkeypatch.setattr(summary, "utcnow", lambda: datetime(2026, 12, 5, 8, 0))
    assert summary.send_daily(db_session) == 1 and "Warehouse summary" in outbox[-1]["subject"]
    db_session.commit()
    assert summary.send_daily(db_session) == 0  # already sent today
    monkeypatch.setattr(summary, "utcnow", lambda: datetime(2026, 12, 6, 6, 0))
    assert summary.send_daily(db_session) == 0  # too early
    assert db_session.scalar(select(SystemSetting).where(SystemSetting.key == summary.KEY)).value == "2026-12-05"


def test_email_settings_need_admin_and_test_reports_missing_setup(admin, manager):
    assert manager.get("/api/settings/email").status_code == 403
    assert admin.get("/api/settings/email").json()["configured"] is (get_settings().email_api_key is not None)
    assert admin.post("/api/settings/email/test", json={}).status_code == 409
