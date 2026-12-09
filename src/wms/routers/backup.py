"""Backup and export: the whole database as a ZIP of CSVs or one Excel workbook (admins), and
any single table as CSV (managers; the people table is admins only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db, utcnow
from ..models import ROLE_RANK, AuditEntry, Role, User
from ..security import require
from ..services import backup

router = APIRouter(prefix="/api", tags=["backup"])
ADMIN_ONLY = {"users"}


def _version() -> dict:
    from ..main import app_version  # main imports this module

    return app_version()


def _file(data: bytes, name: str, media: str) -> Response:
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/backup")
def summary(user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    counts = backup.counts(db)
    is_admin = ROLE_RANK[Role(user.role)] >= ROLE_RANK[Role.admin]
    last = db.scalar(select(AuditEntry).where(AuditEntry.action == "backup.download").order_by(AuditEntry.id.desc()).limit(1))
    return {
        "datasets": [{"name": t.name, "label": backup.DATASETS.get(t.name, t.name.replace("_", " ").capitalize()),
                      "rows": counts[t.name], "allowed": is_admin or t.name not in ADMIN_ONLY, "main": t.name in backup.DATASETS}
                     for t in backup.tables()],
        "total_rows": sum(counts.values()),
        "can_backup": is_admin,
        "last_backup": {"at": last.created_at.isoformat() + "Z", "by": last.actor, "format": (last.detail or {}).get("format"),
                        "days_ago": (utcnow() - last.created_at).days} if last else None,
        "left_out": ["Password hashes", "Invite and reset links"],
    }


@router.get("/backup/download")
def download(format: str = Query(default="zip", pattern="^(zip|xlsx)$"), user: User = Depends(require(Role.admin)),
             db: Session = Depends(get_db)):
    version = _version()
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    if format == "xlsx":
        data, name, media = backup.excel_backup(db, version), f"warehouse-backup-{stamp}.xlsx", \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data, name, media = backup.zip_backup(db, version), f"warehouse-backup-{stamp}.zip", "application/zip"
    audit.record(db, "backup.download", "system", None, f"{user.email} downloaded a full backup ({format.upper()}, "
                 f"{len(data) // 1024:,} KB)", user=user, format=format, size=len(data))
    db.commit()
    return _file(data, name, media)


@router.get("/export/{name}")
def export_table(name: str, user: User = Depends(require(Role.manager)), db: Session = Depends(get_db)):
    t = backup.table(name)
    if t is None:
        raise HTTPException(404, "No such table.")
    if name in ADMIN_ONLY and ROLE_RANK[Role(user.role)] < ROLE_RANK[Role.admin]:
        raise HTTPException(403, "Only admins can export people.")
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    return _file(backup.table_csv(db, t).encode(), f"{name}-{stamp}.csv", "text/csv; charset=utf-8")
