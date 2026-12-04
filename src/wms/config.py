"""Runtime configuration, read from environment variables (prefix WMS_) or a .env file."""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WMS_", env_file=".env", extra="ignore")

    # postgresql+psycopg://user:pass@host/db in production; SQLite works for quick local runs and tests.
    # WMS_DATABASE_URL wins; DATABASE_URL (what Neon, Render and most hosts set) is the fallback.
    # With Neon, use the pooled URL here: migrations automatically use the direct one.
    database_url: str = Field(default="sqlite:///./wms.db", validation_alias=AliasChoices("WMS_DATABASE_URL", "DATABASE_URL"))
    secret_key: str = "dev-only-insecure-key-change-me-in-production"  # set WMS_SECRET_KEY in production
    access_token_minutes: int = 12 * 60
    cookie_secure: bool = False         # True behind HTTPS
    run_worker: bool = True             # robots, cameras, nightly forecast, backorder retries
    simulate_robots: bool = True        # built-in robot fleet; set False when a real fleet manager confirms picks
    demo: bool = False                  # demo accounts, generated orders, simulated cameras/robots
    demo_order_interval_s: float = 20.0
    worker_tick_s: float = 1.0
    frontend_dist: str = "frontend/dist"
    # First administrator, created on start-up if that email doesn't exist yet (handy on hosts
    # without a shell). The password is only used once; change it later on the Account page.
    admin_email: str | None = None
    admin_password: str | None = None
    admin_name: str = "Administrator"
    # Email (optional): a Resend API key and a sender like "Warehouse Control <alerts@yourdomain.com>".
    # Without them, invite/reset links are shown on screen to copy, as before.
    email_api_key: str | None = None
    email_from: str | None = None
    public_url: str | None = None  # e.g. https://warehouse-wms-yh3k.onrender.com, used for links in emails

    @field_validator("database_url")
    @classmethod
    def _normalise(cls, v: str) -> str:
        # Hosted Postgres providers hand out postgres:// URLs; SQLAlchemy needs the driver named.
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://"):]
        if v.startswith("postgresql://"):
            v = "postgresql+psycopg://" + v[len("postgresql://"):]
        return v

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
