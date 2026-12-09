"""Backup and export: every table as CSV (in one ZIP) or as one Excel workbook.

What's left out, on purpose
- users.password_hash: a backup file gets emailed and copied around; hashes stay in the database.
- auth_tokens: invite and reset links. They're short-lived and useless after a restore.
Everything else is exported as-is, ids included, so rows still point at each other.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Base

EXCLUDED_TABLES = {"auth_tokens"}
EXCLUDED_COLUMNS = {"users": {"password_hash"}}

# Friendly names and order for the page; tables not listed here come after, under their own name.
DATASETS = {
    "products": "Products", "warehouses": "Warehouses", "locations": "Bins", "stock": "Stock per bin",
    "customers": "Customers", "orders": "Orders", "order_lines": "Order lines",
    "purchase_orders": "Purchase orders", "po_lines": "Purchase order lines",
    "returns": "Returns", "return_lines": "Return lines", "stock_counts": "Stock counts",
    "stock_movements": "Stock movements (ledger)", "audit_log": "Activity log", "users": "People (no passwords)",
}


def tables() -> list:
    order = {name: i for i, name in enumerate(DATASETS)}
    ts = [t for t in Base.metadata.sorted_tables if t.name not in EXCLUDED_TABLES]
    return sorted(ts, key=lambda t: (order.get(t.name, len(order)), t.name))


def table(name: str):
    t = Base.metadata.tables.get(name)
    return None if t is None or name in EXCLUDED_TABLES else t


def columns(t) -> list:
    skip = EXCLUDED_COLUMNS.get(t.name, set())
    return [c for c in t.columns if c.name not in skip]


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.isoformat() + ("Z" if v.tzinfo is None else "")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return v


def rows(db: Session, t):
    cols = columns(t)
    pk = list(t.primary_key.columns)
    for r in db.execute(select(*cols).order_by(*pk)).yield_per(2000):
        yield [_cell(v) for v in r]


def counts(db: Session) -> dict[str, int]:
    return {t.name: db.scalar(select(func.count()).select_from(t)) or 0 for t in tables()}


def table_csv(db: Session, t) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c.name for c in columns(t)])
    w.writerows(rows(db, t))
    return buf.getvalue()


def manifest(db: Session, version: dict) -> dict:
    try:
        revision = db.scalar(text("select version_num from alembic_version"))
    except Exception:  # noqa: BLE001 - tests build the schema without Alembic
        db.rollback()
        revision = None
    return {"created_at": utcnow().isoformat() + "Z", "app_commit": version.get("commit"), "schema_revision": revision,
            "tables": counts(db), "left_out": ["users.password_hash", "auth_tokens (invite and reset links)"]}


def zip_backup(db: Session, version: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for t in tables():
            z.writestr(f"{t.name}.csv", table_csv(db, t))
        z.writestr("manifest.json", json.dumps(manifest(db, version), indent=2))
        z.writestr("README.txt", README)
    return buf.getvalue()


def excel_backup(db: Session, version: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    info = wb.create_sheet("About")
    m = manifest(db, version)
    for row in (["Warehouse Control backup"], ["Created (UTC)", m["created_at"]], ["App version", m["app_commit"]],
                ["Schema revision", m["schema_revision"]], ["Left out", "; ".join(m["left_out"])], [],
                ["Sheet", "Rows"], *([DATASETS.get(n, n)[:31], c] for n, c in m["tables"].items())):
        info.append(row)
    for t in tables():
        ws = wb.create_sheet(DATASETS.get(t.name, t.name)[:31])
        ws.append([c.name for c in columns(t)])
        for r in rows(db, t):
            ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


README = """Warehouse Control backup
========================
One CSV file per table, with a header row. Ids are kept, so rows still point at each other
(order_lines.order_id -> orders.id, stock.location_id -> locations.id, and so on).
manifest.json says when the backup was made, by which app version and schema revision, and
how many rows each table had.

Left out on purpose: password hashes (users must set a new password after a restore) and
invite/reset links.

Open any file in Excel, Numbers or Google Sheets.
"""
