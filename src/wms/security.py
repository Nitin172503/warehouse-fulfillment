"""Passwords, session tokens, and role checks.

Browsers get a signed JWT in an HttpOnly, SameSite=Lax cookie (not readable by JavaScript).
Scripts and devices (cameras, robot fleet managers) can send the same token as
`Authorization: Bearer <token>`. State-changing requests must be JSON, which a cross-site
form cannot send, so cookies alone can't be used for CSRF.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, WebSocket, status
from sqlalchemy.orm import Session

from . import guest
from .config import get_settings
from .db import get_db
from .models import ROLE_RANK, Role, User

COOKIE = "wms_session"
ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


NO_PASSWORD = "!"  # stored for invited users: never matches any password


def new_link_token() -> tuple[str, str]:
    """(token for the link, hash to store)."""
    token = secrets.token_urlsafe(32)
    return token, hash_link_token(token)


def hash_link_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


LINK_LIFETIME = {"invite": timedelta(days=7), "reset": timedelta(hours=24)}


def create_token(user: User) -> str:
    s = get_settings()
    now = int(time.time())  # epoch seconds; never derive from naive datetimes (they read as local time)
    payload = {"sub": str(user.id), "role": user.role, "ver": user.token_version or 0,
               "iat": now, "exp": now + s.access_token_minutes * 60}
    return jwt.encode(payload, s.secret_key, algorithm=ALGORITHM)


def create_guest_token() -> str:
    now = int(time.time())
    return jwt.encode({"sub": guest.GUEST_SUBJECT, "iat": now, "exp": now + guest.GUEST_MINUTES * 60},
                      get_settings().secret_key, algorithm=ALGORITHM)


def _payload(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        return jwt.decode(token, get_settings().secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


def is_guest_request(request: Request) -> bool:
    payload = _payload(_token_from(request.headers, request.cookies))
    return bool(payload and payload.get("sub") == guest.GUEST_SUBJECT)


def _user_from_token(token: str | None, db: Session) -> User | None:
    payload = _payload(token)
    if not payload:
        return None
    if payload.get("sub") == guest.GUEST_SUBJECT:
        return guest.guest_user() if guest.allowed(db) else None  # switching it off ends guest visits at once
    user = db.get(User, int(payload.get("sub", 0)))
    if not user or not user.is_active or not user.approved:
        return None
    if payload.get("ver", 0) != (user.token_version or 0):  # password changed or signed out everywhere
        return None
    return user


def _token_from(headers, cookies) -> str | None:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return cookies.get(COOKIE)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = _user_from_token(_token_from(request.headers, request.cookies), db)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.cookies.get(COOKIE) \
            and not request.headers.get("authorization") \
            and "application/json" not in request.headers.get("content-type", ""):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Requests must be JSON.")
    return user


def websocket_user(ws: WebSocket, db: Session) -> User | None:
    return _user_from_token(_token_from(ws.headers, ws.cookies) or ws.query_params.get("token"), db)


def require(role: Role):
    """Dependency: the signed-in user must have at least `role`."""

    def check(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        if ROLE_RANK[Role(user.role)] < ROLE_RANK[role]:
            from .roles import label

            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs the {label(db, role.value)} role or higher.")
        return user

    return check


def can(user: User, role: Role) -> bool:
    return ROLE_RANK[Role(user.role)] >= ROLE_RANK[role]


class LoginThrottle:
    """At most `limit` failed sign-ins per key per `window` seconds (in-memory, per process)."""

    def __init__(self, limit: int = 8, window: float = 300) -> None:
        self.limit, self.window = limit, window
        self.failures: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        q, now = self.failures[key], time.monotonic()
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again in a few minutes.")

    def fail(self, key: str) -> None:
        self.failures[key].append(time.monotonic())

    def reset(self, key: str) -> None:
        self.failures.pop(key, None)


throttle = LoginThrottle()
