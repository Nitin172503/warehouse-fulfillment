"""Audit trail helper. Every meaningful change, by a person or an agent, goes through `record`."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .db import emit
from .models import AuditEntry, User


def actor_of(user: User | None, fallback: str = "system") -> str:
    return f"user:{user.email}" if user else fallback


def record(
    db: Session,
    action: str,
    entity: str,
    entity_id: Any,
    summary: str,
    *,
    user: User | None = None,
    actor: str | None = None,
    level: str = "info",
    **detail: Any,
) -> AuditEntry:
    entry = AuditEntry(
        actor=actor or actor_of(user),
        user_id=user.id if user else None,
        action=action,
        entity=entity,
        entity_id=None if entity_id is None else str(entity_id),
        summary=summary[:400],
        level=level,
        detail=detail or None,
    )
    db.add(entry)
    emit(db, "activity", action=action, level=level)
    return entry
