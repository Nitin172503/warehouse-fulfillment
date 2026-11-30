from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import Role, User
from ..schemas import LoginIn, PasswordChangeIn, UserCreateIn, UserUpdateIn, user_out
from ..security import COOKIE, create_token, current_user, hash_password, require, throttle, verify_password
from ..services.seed import DEMO_PASSWORD, DEMO_USERS

router = APIRouter(prefix="/api", tags=["auth & users"])


@router.get("/auth/config")
def auth_config():
    """What the sign-in page needs to know (demo accounts are listed only in demo mode)."""
    s = get_settings()
    return {"demo": s.demo,
            "demo_accounts": [{"email": e, "name": n, "role": r.value} for e, n, r in DEMO_USERS] if s.demo else [],
            "demo_password": DEMO_PASSWORD if s.demo else None}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    key = f"{body.email.lower()}|{request.client.host if request.client else '-'}"
    throttle.check(key)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        throttle.fail(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    throttle.reset(key)
    user.last_login_at = utcnow()
    db.commit()
    s = get_settings()
    response.set_cookie(COOKIE, create_token(user), max_age=s.access_token_minutes * 60, httponly=True,
                        samesite="lax", secure=s.cookie_secure, path="/")
    return {"user": user_out(user)}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return {"user": user_out(user)}


@router.post("/auth/token")
def token(user: User = Depends(current_user)):
    """A bearer token for scripts and devices (cameras, robot fleet managers)."""
    return {"access_token": create_token(user), "token_type": "bearer",
            "expires_in": get_settings().access_token_minutes * 60}


@router.post("/auth/password")
def change_password(body: PasswordChangeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if get_settings().demo and user.email in {e for e, _, _ in DEMO_USERS}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo account passwords can't be changed.")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect.")
    user.password_hash = hash_password(body.new_password)
    audit.record(db, "user.password", "user", user.email, f"{user.email} changed their password", user=user)
    db.commit()
    return {"ok": True}


# --- user management (admin) --------------------------------------------------
def is_demo_account(user: User) -> bool:
    return get_settings().demo and user.email in {e for e, _, _ in DEMO_USERS}


@router.get("/users")
def list_users(_: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.created_at))]


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with that email already exists.")
    if is_demo_account(admin) and body.role == Role.admin.value:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts can't create administrators.")
    user = User(email=body.email.lower(), name=body.name, role=body.role, password_hash=hash_password(body.password))
    db.add(user)
    audit.record(db, "user.create", "user", user.email, f"{admin.email} added {user.email} as {user.role}", user=admin)
    db.commit()
    return user_out(user)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")
    if is_demo_account(admin) and ((user.role == Role.admin.value and not is_demo_account(user))
                                   or body.role == Role.admin.value):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts can't change or create administrators.")
    if user.id == admin.id and (body.role not in (None, Role.admin.value) or body.is_active is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't demote or deactivate your own account.")
    changes = []
    if body.name is not None:
        user.name = body.name
    if body.role is not None and body.role != user.role:
        changes.append(f"role {user.role} → {body.role}")
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        changes.append("activated" if body.is_active else "deactivated")
        user.is_active = body.is_active
    if body.password:
        user.password_hash = hash_password(body.password)
        changes.append("password reset")
    if changes:
        audit.record(db, "user.update", "user", user.email, f"{admin.email} updated {user.email}: {', '.join(changes)}",
                     user=admin)
    db.commit()
    return user_out(user)
