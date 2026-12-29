"""View-only guest access: look around without an account.

A guest has no row in the database, only a short-lived signed session. Three rules, all applied in
one place (`guard`, in front of every API route) so a new endpoint is private until it is listed here:

1. Guests can only read: anything but a GET is refused.
2. Only the paths in `READABLE` can be read. Customers, users, backups, exports, notifications and
   settings are not on the list.
3. Whatever is sent back goes through `scrub`, which removes the names, contact details and
   free-text notes of customers, staff and suppliers.

Search boxes must not confirm a hidden name either, so endpoints that search by customer, note or
person check `user.is_guest` and leave those columns out.

Off until an administrator turns it on in Settings.
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from .models import Role, SystemSetting, User

GUEST_SUBJECT = "guest"
GUEST_MINUTES = 120
AUTH_SETTINGS_KEY = "auth_settings"

# Reachable without signing in, so a guest session must not get in their way (e.g. signing in properly).
PUBLIC = re.compile(r"/api/(health|docs(/.*)?|openapi\.json|auth/(config|login|logout|guest|signup|forgot|link))")

READABLE = re.compile(
    r"/api/(auth/me|home|dashboard|activity|search"
    r"|orders(/\d+)?|allocations|returns(/\d+)?"
    r"|products(/\d+/detail)?|inventory(/(alerts|bins|lookup|movements))?|locations|lots"
    r"|counts(/aisles)?|settings/inventory|vision/observations"
    r"|warehouses(/\d+/floor)?|purchase-orders|forecast/(suggestions|\d+)|reports(/shrink)?)")

HIDDEN_CUSTOMER = "Customer (hidden)"
HIDDEN_SUPPLIER = "Supplier (hidden)"
SOMEONE = "A team member"
MASKED = {"customer": HIDDEN_CUSTOMER, "supplier": HIDDEN_SUPPLIER, "counted_by": SOMEONE, "decided_by": SOMEONE}
REMOVED = {"customer_id", "destination", "email", "phone", "address", "city", "postcode", "note", "decision_note"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
REQUESTED_BY = re.compile(r"(requested by ).+", re.IGNORECASE | re.DOTALL)

# Activity log: which entries a guest sees, and whose wording never contains a name or a typed note.
ACTIVITY_ENTITIES = ("order", "purchase_order", "return", "location", "warehouse", "product", "lot", "forecast")
SAFE_SUMMARIES = {"route", "reroute", "pick.short", "vision.fix", "forecast.run", "order.ship", "order.cancel",
                  "return.receive", "return.cancel", "po.cancel", "stock.reservations_cut", "warehouse.online",
                  "warehouse.offline"}


def allowed(db: Session) -> bool:
    row = db.get(SystemSetting, AUTH_SETTINGS_KEY)
    return bool(row and isinstance(row.value, dict) and row.value.get("allow_guest"))


def guest_user() -> User:
    """A stand-in for the signed-in person. Never add it to a database session."""
    user = User(id=0, email="", name="Guest", role=Role.viewer.value, is_active=True, approved=True,
                token_version=0, password_hash="!")
    user.is_guest = True
    return user


def _audit_entry(d: dict) -> dict:
    label = d["action"].replace(".", " ").replace("_", " ").capitalize()
    safe = d["action"] in SAFE_SUMMARIES
    known = d.get("entity") in ACTIVITY_ENTITIES
    return {**d, "summary": d["summary"] if safe else f"{label}: {d['entity_id']}" if known and d.get("entity_id") else label,
            "entity_id": d.get("entity_id") if known else None, "detail": None}


def scrub(value: Any) -> Any:
    """A copy of a JSON value without anything that identifies a customer, colleague or supplier."""
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return EMAIL.sub("(hidden)", value)
    if not isinstance(value, dict):
        return value
    if {"action", "actor", "summary"} <= value.keys():
        value = _audit_entry(value)
    out = {}
    for k, v in value.items():
        if k in REMOVED:
            v = None
        elif k in MASKED:
            v = MASKED[k] if v else None
        elif k == "actor" and isinstance(v, str) and v.startswith("user:"):
            v = f"user:{SOMEONE}"
        elif k == "priority_reason" and isinstance(v, str):
            v = REQUESTED_BY.sub(r"\1a team member", v)
        elif k == "reason" and "supplier" in value:  # typed on purchase orders; a fixed code everywhere else
            v = None
        out[k] = scrub(v)
    return out


async def guard(request: Request, call_next) -> Response:
    """Middleware: hold guest sessions to the rules above. Everyone else passes straight through."""
    from .security import is_guest_request

    path = request.url.path
    if not path.startswith("/api/") or PUBLIC.fullmatch(path) or not is_guest_request(request):
        return await call_next(request)
    if request.method != "GET":
        return JSONResponse({"detail": "Guests can look around but not change anything. Sign in to do this."}, status_code=403)
    if not READABLE.fullmatch(path):
        return JSONResponse({"detail": "This isn't shown to guests. Sign in to see it."}, status_code=403)
    response = await call_next(request)
    body = b"".join([chunk async for chunk in response.body_iterator])
    if not response.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"detail": "This isn't shown to guests. Sign in to see it."}, status_code=403)
    return JSONResponse(scrub(json.loads(body)), status_code=response.status_code)
