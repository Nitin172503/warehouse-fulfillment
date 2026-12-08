"""Integrations page: every built-in integration is listed with live numbers and an honest status."""

from datetime import timedelta

from wms import worker
from wms.config import get_settings
from wms.db import utcnow
from wms.models import Warehouse

KEYS = {"robots", "cameras", "forecasting", "routing", "replenishment", "scanner", "email", "database", "simulator"}


def by_key(client):
    r = client.get("/api/integrations")
    assert r.status_code == 200, r.text
    return {i["key"]: i for i in r.json()["items"]}


def test_lists_every_integration_with_links(manager):
    items = by_key(manager)
    assert set(items) == KEYS
    assert items["simulator"]["external"] and items["simulator"]["link"].startswith("https://")
    assert items["robots"]["stats"][0]["value"] > 0  # the seeded fleet
    assert items["email"]["status"] == "not_set_up" and items["email"]["note"]
    # the camera card carries its on/off switch (the test database starts with it off)
    assert items["cameras"]["status"] == "off" and items["cameras"]["toggle"] == {"setting": "auto_count", "value": False}


def test_only_managers_and_admins_can_see_it(viewer, operator, admin):
    assert viewer.get("/api/integrations").status_code == 403
    assert operator.get("/api/integrations").status_code == 403
    assert admin.get("/api/integrations").status_code == 200


def test_status_follows_the_worker_heartbeat(manager, monkeypatch):
    monkeypatch.setattr(get_settings(), "run_worker", True)
    monkeypatch.setattr(worker, "HEARTBEATS", {})
    assert by_key(manager)["robots"]["status"] == "waiting"  # nothing has run yet

    worker.HEARTBEATS["robots"] = {"at": utcnow(), "ok": True}
    robots = by_key(manager)["robots"]
    assert robots["status"] == "on" and robots["last_run"]

    worker.HEARTBEATS["robots"] = {"at": utcnow(), "ok": False}
    assert by_key(manager)["robots"]["status"] == "attention"

    worker.HEARTBEATS["robots"] = {"at": utcnow() - timedelta(minutes=30), "ok": True}
    assert by_key(manager)["robots"]["status"] == "attention"  # stale


def test_offline_site_flags_routing(manager, db_session):
    site = db_session.query(Warehouse).first()
    site.is_online = False
    db_session.commit()
    routing = by_key(manager)["routing"]
    assert routing["status"] == "attention" and "offline" in routing["note"]
