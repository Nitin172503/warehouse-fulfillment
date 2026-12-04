"""Fixtures for the WMS back end.

Tests run on a throwaway SQLite database by default. Set WMS_TEST_DATABASE_URL to a
PostgreSQL URL (as CI does) to run the same suite against Postgres; every table is dropped
and recreated per test.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_tmp = Path(tempfile.mkdtemp(prefix="wms-tests-"))
TEST_URL = os.environ.get("WMS_TEST_DATABASE_URL") or f"sqlite:///{_tmp / 'test.db'}"
os.environ.update(WMS_DATABASE_URL=TEST_URL, WMS_DEMO="1", WMS_RUN_WORKER="0")

from wms import db as database  # noqa: E402  (after the environment is set)
from wms.config import get_settings  # noqa: E402
from wms.db import Base  # noqa: E402
from wms.main import create_app  # noqa: E402
from wms.services.seed import DEMO_PASSWORD, seed  # noqa: E402

get_settings.cache_clear()


@pytest.fixture()
def db_session():
    database.configure(TEST_URL)
    Base.metadata.drop_all(database.engine)
    Base.metadata.create_all(database.engine)
    with database.SessionLocal() as s:
        seed(s, demo=True, orders_per_day=300)
        # most tests are about people counting; camera tests switch it back on
        from wms.models import SystemSetting
        s.add(SystemSetting(key="inventory_settings", value={"auto_count": False}))
        s.commit()
    with database.SessionLocal() as s:
        yield s
    database.engine.dispose()


@pytest.fixture()
def app(db_session):
    return create_app(start_background=False)


def login(client: TestClient, role: str) -> TestClient:
    r = client.post("/api/auth/login", json={"email": f"{role}@example.com", "password": DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def manager(app):
    with TestClient(app) as c:
        yield login(c, "manager")


@pytest.fixture()
def operator(app):
    with TestClient(app) as c:
        yield login(c, "operator")


@pytest.fixture()
def viewer(app):
    with TestClient(app) as c:
        yield login(c, "viewer")


@pytest.fixture()
def admin(app):
    with TestClient(app) as c:
        yield login(c, "admin")
