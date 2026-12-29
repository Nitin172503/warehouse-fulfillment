"""FastAPI application: API under /api, live updates at /api/ws, the React app everywhere else.

Run locally:  uv run wms serve        (or: uv run uvicorn wms.main:app --reload)
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import db as database
from .config import Settings, get_settings
from .guest import guard
from .headers import security_headers
from .realtime import hub
from .routers import (auth, backup, counts, lots, customers, insights, integrations, inventory, orders, planning, reports,
                      returns, warehouses, workspace)
from .security import websocket_user
from .services.fulfillment import OrderError
from .services.inventory import StockError
from .services.lots import LotError
from .services.purchasing import POError
from .services.returns import ReturnError

log = logging.getLogger("wms")


MEDIA_TYPES = {".webmanifest": "application/manifest+json"}


class ImmutableFiles(StaticFiles):
    """Built files have a content hash in their name, so browsers may keep them for a year."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def app_version() -> dict:
    """Which code is running: Render sets RENDER_GIT_COMMIT; locally we ask git; else "dev"."""
    import os
    import subprocess

    sha = os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("WMS_VERSION")
    if not sha:
        try:
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=2).stdout.strip()
        except Exception:  # noqa: BLE001 - no git in the container
            sha = ""
    return {"commit": (sha or "dev")[:7], "started_at": STARTED_AT}
ROOT = Path(__file__).resolve().parents[2]
STARTED_AT = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def migrate() -> None:
    """Bring the schema up to date (Alembic). Safe to run on every start."""
    from alembic import command
    from alembic.config import Config

    root = ROOT if (ROOT / "alembic.ini").is_file() else Path.cwd()  # source checkout or container workdir
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    # schema changes go over a direct connection, not through the connection pooler
    cfg.set_main_option("sqlalchemy.url", database.direct_url(get_settings().database_url).replace("%", "%%"))
    command.upgrade(cfg, "head")


def seed_if_empty(settings: Settings) -> None:
    from .services.seed import seed

    with database.SessionLocal() as s:
        if seed(s, demo=settings.demo, orders_per_day=86400 / max(1.0, settings.demo_order_interval_s) if settings.demo else 600):
            s.commit()
            log.info("seeded an empty database (demo=%s)", settings.demo)


def retire_demo_accounts(settings: Settings) -> int:
    """Outside demo mode the shared demo accounts (public password) must not work: deactivate them
    and end their sessions. Turning demo mode back on re-enables them. Returns accounts changed."""
    from sqlalchemy import select

    from . import audit
    from .models import User
    from .services.seed import DEMO_USERS

    emails = [e for e, _, _ in DEMO_USERS]
    changed = 0
    with database.SessionLocal() as s:
        for u in s.scalars(select(User).where(User.email.in_(emails))):
            if settings.demo and not u.is_active:
                u.is_active = True
                changed += 1
            elif not settings.demo and u.is_active:
                u.is_active = False
                u.token_version = (u.token_version or 0) + 1  # signs out anyone using it right now
                changed += 1
        if changed:
            audit.record(s, "user.demo_accounts", "system", None,
                         f"Demo accounts {'re-enabled (demo mode on)' if settings.demo else 'disabled: demo mode is off'}",
                         actor="system", level="info" if settings.demo else "warning")
            s.commit()
            log.info("demo accounts %s (%d)", "enabled" if settings.demo else "disabled", changed)
    return changed


def ensure_admin(settings: Settings) -> None:
    """Create the administrator named by WMS_ADMIN_EMAIL / WMS_ADMIN_PASSWORD if it doesn't exist."""
    if not settings.admin_email:
        return
    from sqlalchemy import func, select

    from . import audit
    from .models import Role, User
    from .security import hash_password

    email = settings.admin_email.strip().lower()
    with database.SessionLocal() as s:
        if s.scalar(select(User).where(func.lower(User.email) == email)):
            return
        if not settings.admin_password or len(settings.admin_password) < 10:
            log.error("WMS_ADMIN_EMAIL is set but WMS_ADMIN_PASSWORD is missing or shorter than 10 characters; "
                      "no administrator was created")
            return
        s.add(User(email=email, name=settings.admin_name, role=Role.admin.value,
                   password_hash=hash_password(settings.admin_password)))
        audit.record(s, "user.create", "user", email, f"Administrator {email} created from start-up settings",
                     actor="system")
        s.commit()
        log.info("created administrator %s", email)


def create_app(settings: Settings | None = None, *, start_background: bool = True) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        hub.bind(asyncio.get_running_loop())
        worker = None
        if start_background:
            migrate()
            seed_if_empty(settings)
            ensure_admin(settings)
            retire_demo_accounts(settings)
            if settings.run_worker:
                from .worker import Worker

                worker = Worker()
                worker.start()
        yield
        if worker:
            worker.stop()

    app = FastAPI(title="Warehouse Management System", version="0.3.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)

    for r in (auth, orders, customers, inventory, counts, warehouses, planning, insights, workspace, reports,
              integrations, returns, backup, lots):
        app.include_router(r.router)

    # --- browser security headers -----------------------------------------
    dist = (ROOT / settings.frontend_dist) if not Path(settings.frontend_dist).is_absolute() else Path(settings.frontend_dist)
    common_headers, csp = security_headers(dist, https=settings.cookie_secure)

    app.middleware("http")(guard)  # what guests may read; runs inside the headers middleware below

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in common_headers.items():
            response.headers.setdefault(k, v)
        if not request.url.path.startswith(("/api/docs", "/api/openapi.json")):
            response.headers.setdefault("Content-Security-Policy", csp)
        return response

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        # Log the details for the administrator; show people a plain message instead of a stack trace.
        ref = uuid4().hex[:8]
        log.exception("Unexpected error %s on %s %s", ref, request.method, request.url.path)
        return JSONResponse({"detail": f"Something went wrong on our side. Please try again. "
                                       f"If it keeps happening, tell your administrator (reference {ref})."},
                            status_code=500)

    @app.exception_handler(OrderError)
    @app.exception_handler(POError)
    @app.exception_handler(StockError)
    @app.exception_handler(ReturnError)
    @app.exception_handler(LotError)
    async def business_rule(_: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/api/health", tags=["system"])
    def health():
        with database.SessionLocal() as s:
            s.execute(text("select 1"))
        return {"ok": True, "demo": settings.demo, "version": app_version()}

    @app.websocket("/api/ws")
    async def ws(socket: WebSocket):
        with database.SessionLocal() as s:
            user = websocket_user(socket, s)
        if not user:
            await socket.close(code=4401)
            return
        await hub.connect(socket, guest=user.is_guest)
        try:
            while True:
                await socket.receive_text()  # clients send pings; we only push
        except WebSocketDisconnect:
            pass
        finally:
            hub.disconnect(socket)

    # --- the React app ------------------------------------------------------
    if (dist / "assets").is_dir():
        app.mount("/assets", ImmutableFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        file = dist / path
        if path and file.is_file() and dist in file.resolve().parents:
            # the service worker, manifest and offline page must update as soon as a new version ships
            fresh = file.suffix in {".js", ".webmanifest", ".html"}
            return FileResponse(file, media_type=MEDIA_TYPES.get(file.suffix),
                                headers={"Cache-Control": "no-cache"} if fresh else {"Cache-Control": "public, max-age=86400"})
        index = dist / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse("<h1>Front end not built</h1><p>Run <code>npm run build</code> in <code>frontend/</code>, "
                            "or use the dev server on port 5173. The API docs are at <a href='/api/docs'>/api/docs</a>.</p>")

    return app


app = create_app()
