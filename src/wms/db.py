"""Database engine, sessions, and post-commit event publishing."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import create_engine, event, make_url
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # stored as naive UTC everywhere


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        return engine
    connect_args: dict[str, Any] = {}
    if is_pooled(url):
        # PgBouncer (transaction mode) can't keep server-side prepared statements between transactions
        connect_args["prepare_threshold"] = None
    # pre_ping + recycle: serverless Postgres (Neon) suspends when idle and drops connections
    return create_engine(url, pool_pre_ping=True, pool_recycle=300, pool_size=5, max_overflow=5,
                         connect_args=connect_args)


def is_pooled(url: str) -> bool:
    """Neon's pooled endpoints have '-pooler' in the host name."""
    return "-pooler." in (make_url(url).host or "")


def direct_url(url: str) -> str:
    """The direct (unpooled) URL for a pooled Neon URL, for migrations; other URLs are returned unchanged."""
    u = make_url(url)
    if not is_pooled(url):
        return url
    return u.set(host=u.host.replace("-pooler.", ".", 1)).render_as_string(hide_password=False)


engine = make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def configure(url: str) -> None:
    """Point the app at another database (tests)."""
    global engine
    engine = make_engine(url)
    SessionLocal.configure(bind=engine)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --- events published only after the transaction commits ------------------
Listener = Callable[[list[dict[str, Any]]], None]
_listeners: list[Listener] = []


def on_commit_events(fn: Listener) -> None:
    _listeners.append(fn)


def emit(db: Session, kind: str, **data: Any) -> None:
    """Queue a realtime event; delivered to subscribers once `db` commits, dropped on rollback."""
    db.info.setdefault("events", []).append({"type": kind, **data})


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    events = session.info.pop("events", None)
    if events:
        for fn in _listeners:
            fn(events)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop("events", None)
