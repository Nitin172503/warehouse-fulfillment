"""Command line: `uv run wms <command>`.

  serve          run the web app (API + front end + background worker)
  init           apply database migrations and load starter data
  create-admin   add an administrator account
  worker         run the background worker on its own (set WMS_RUN_WORKER=0 on web instances)
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import signal
import sys


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="wms", description="Warehouse management system")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web app")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    s.add_argument("--reload", action="store_true")
    i = sub.add_parser("init", help="migrate the database and load starter data")
    i.add_argument("--demo", action="store_true", help="also create demo accounts")
    a = sub.add_parser("create-admin", help="add an administrator")
    a.add_argument("--email", required=True)
    a.add_argument("--name", required=True)
    sub.add_parser("worker", help="run the background worker alone")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("wms.main:app", host=args.host, port=args.port, reload=args.reload, proxy_headers=True,
                    forwarded_allow_ips="*")
        return

    from .config import get_settings
    from .db import SessionLocal
    from .main import migrate

    if args.cmd == "init":
        from .services.seed import seed

        migrate()
        with SessionLocal() as db:
            created = seed(db, demo=args.demo or get_settings().demo)
            db.commit()
        print("Database ready." + (" Starter data loaded." if created else " (Data already present; nothing loaded.)"))
    elif args.cmd == "create-admin":
        from sqlalchemy import select

        from .models import Role, User
        from .security import hash_password

        migrate()
        password = os.environ.get("WMS_ADMIN_PASSWORD") or getpass.getpass("Password (min 10 characters): ")
        if len(password) < 10:
            sys.exit("Password must be at least 10 characters.")
        with SessionLocal() as db:
            if db.scalar(select(User).where(User.email == args.email.lower())):
                sys.exit(f"{args.email} already exists.")
            db.add(User(email=args.email.lower(), name=args.name, role=Role.admin.value, password_hash=hash_password(password)))
            db.commit()
        print(f"Admin {args.email} created.")
    elif args.cmd == "worker":
        from .worker import Worker

        migrate()
        w = Worker()
        w.start()
        signal.signal(signal.SIGTERM, lambda *_: w.stop_event.set())
        try:
            while not w.stop_event.wait(1):
                pass
        except KeyboardInterrupt:
            pass
        w.stop()


if __name__ == "__main__":
    main()
