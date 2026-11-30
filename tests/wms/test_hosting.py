"""Settings and connection handling for hosted PostgreSQL (Neon on Render)."""

from wms.config import Settings
from wms.db import direct_url, is_pooled, make_engine  # noqa: F401

POOLED = "postgresql://u:p%40ss@ep-cool-name-123-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require"


def test_database_url_falls_back_to_DATABASE_URL(monkeypatch):
    monkeypatch.delenv("WMS_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db")
    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u:p@host/db"
    monkeypatch.setenv("WMS_DATABASE_URL", "postgresql://u:p@other/db")
    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u:p@other/db"  # the app's own setting wins


def test_pooled_neon_urls_migrate_over_a_direct_connection():
    assert is_pooled(POOLED)
    direct = direct_url(POOLED)
    assert "-pooler" not in direct and "ep-cool-name-123.us-east-2.aws.neon.tech" in direct
    assert "p%40ss" in direct and "sslmode=require" in direct and "channel_binding=require" in direct
    plain = "postgresql://u:p@localhost/wms"
    assert not is_pooled(plain) and direct_url(plain) == plain


def test_pooled_engine_disables_server_side_prepared_statements(monkeypatch):
    import wms.db as db

    seen = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kw: seen.update(url=url, **kw))
    make_engine(POOLED)
    assert seen["connect_args"] == {"prepare_threshold": None} and seen["pool_pre_ping"] and seen["pool_recycle"] == 300
    make_engine("postgresql://u:p@localhost/wms")
    assert seen["connect_args"] == {}
