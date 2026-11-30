"""Display names for the four roles. The permissions behind them never change; an admin can
rename what people see (e.g. "Operator" → "Picker", "Admin" → "Owner")."""

from __future__ import annotations

from sqlalchemy.orm import Session

from .models import Role, SystemSetting

KEY = "role_labels"
DEFAULT_LABELS = {Role.admin.value: "Admin", Role.manager.value: "Manager",
                  Role.operator.value: "Operator", Role.viewer.value: "Viewer"}


def role_labels(db: Session) -> dict[str, str]:
    row = db.get(SystemSetting, KEY)
    saved = row.value if row and isinstance(row.value, dict) else {}
    return {k: (saved.get(k) or v) for k, v in DEFAULT_LABELS.items()}


def label(db: Session, role: str) -> str:
    return role_labels(db).get(role, role)


def set_role_labels(db: Session, changes: dict[str, str | None]) -> dict[str, str]:
    """Apply changes; an empty value puts the default name back. Names must stay distinct."""
    current = role_labels(db)
    for k, v in changes.items():
        if k in DEFAULT_LABELS:
            current[k] = (v or "").strip() or DEFAULT_LABELS[k]
    lowered = [v.lower() for v in current.values()]
    if len(set(lowered)) != len(lowered):
        raise ValueError("Each role needs a different name.")
    row = db.get(SystemSetting, KEY)
    if row is None:
        db.add(SystemSetting(key=KEY, value=current))
    else:
        row.value = current
    return current
