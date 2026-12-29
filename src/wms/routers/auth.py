"""Signing in and out, sign-up requests, invitations, password resets, and user management.

Accounts come from three places:
- an administrator adds someone (with a temporary password, or an invite link they open to set
  their own password),
- someone requests an account on the sign-up page (if admins allow it); an admin approves it and
  picks the role,
- the first administrator is created from WMS_ADMIN_EMAIL / WMS_ADMIN_PASSWORD or `wms create-admin`.

There is no email service, so invite and reset links are shown to the admin to send themselves.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import audit, guest
from ..config import get_settings
from ..db import emit, get_db, utcnow
from ..models import AuthToken, Role, SystemSetting, User
from ..roles import role_labels, set_role_labels
from ..schemas import (ApproveIn, AuthSettingsIn, ForgotIn, LoginIn, PasswordChangeIn, ProfileIn, RedeemIn,
                       RoleLabelsIn, SignupIn, UserCreateIn, UserUpdateIn, iso, user_out)
from ..security import (COOKIE, LINK_LIFETIME, NO_PASSWORD, create_guest_token, create_token, current_user, hash_link_token,
                        hash_password, new_link_token, require, throttle, verify_password)
from ..services import email
from ..services.seed import DEMO_PASSWORD, DEMO_USERS

router = APIRouter(prefix="/api", tags=["auth & users"])
AUTH_SETTINGS_KEY = guest.AUTH_SETTINGS_KEY


def auth_settings(db: Session) -> dict:
    row = db.get(SystemSetting, AUTH_SETTINGS_KEY)
    return {"allow_signup": True, "allow_guest": False, "daily_summary": True, **(row.value if row and isinstance(row.value, dict) else {})}


def is_demo_account(user: User) -> bool:
    return get_settings().demo and user.email in {e for e, _, _ in DEMO_USERS}


def set_session(response: Response, user: User) -> None:
    s = get_settings()
    response.set_cookie(COOKIE, create_token(user), max_age=s.access_token_minutes * 60, httponly=True,
                        samesite="lax", secure=s.cookie_secure, path="/")


def make_link(db: Session, request: Request, user: User, kind: str, by: User | None) -> dict:
    """Create a one-time link; older unused links of the same kind stop working."""
    db.execute(update(AuthToken).where(AuthToken.user_id == user.id, AuthToken.kind == kind,
                                       AuthToken.used_at.is_(None)).values(used_at=utcnow()))
    token, digest = new_link_token()
    row = AuthToken(user_id=user.id, kind=kind, token_hash=digest, expires_at=utcnow() + LINK_LIFETIME[kind],
                    created_by_id=by.id if by else None)
    db.add(row)
    base = (get_settings().public_url or str(request.base_url)).rstrip("/")
    return {"url": f"{base}/{'invite' if kind == 'invite' else 'reset'}/{token}", "expires_at": iso(row.expires_at),
            "kind": kind}


def email_link(user: User, link: dict, by: User | None) -> bool:
    """Send an invite or reset link to the person. False when email isn't set up (or failed)."""
    who = by.name if by else "An administrator"
    if link["kind"] == "invite":
        return email.send(user.email, "You're invited to Warehouse Control",
                          f"Hi {user.name},\n\n{who} invited you to Warehouse Control. Choose a password to finish setting up your "
                          "account. The link works once and expires in 7 days.", button=("Create my account", link["url"]))
    return email.send(user.email, "Reset your Warehouse Control password",
                      f"Hi {user.name},\n\nUse this link to choose a new password. It works once and expires in 24 hours. "
                      "If you didn't ask for this, you can ignore this email.", button=("Choose a new password", link["url"]))


def email_admins(db: Session, subject: str, text: str, link_path: str, request: Request) -> None:
    admins = [u.email for u in db.scalars(select(User).where(User.role == Role.admin.value, User.is_active.is_(True),
                                                             User.approved.is_(True))) if not is_demo_account(u)]
    base = (get_settings().public_url or str(request.base_url)).rstrip("/")
    email.send(admins, subject, text, button=("Open Users", f"{base}{link_path}"))


def find_link(db: Session, token: str) -> AuthToken | None:
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_link_token(token)))
    if not row or row.used_at is not None or row.expires_at < utcnow():
        return None
    return row


def _ip(request: Request) -> str:
    return request.client.host if request.client else "-"


# --- signing in -----------------------------------------------------------------------------
@router.get("/auth/config")
def auth_config(db: Session = Depends(get_db)):
    """What the sign-in pages need to know (demo accounts are listed only in demo mode)."""
    s = get_settings()
    prefs = auth_settings(db)
    return {"demo": s.demo, "allow_signup": prefs["allow_signup"], "allow_guest": prefs["allow_guest"], "role_labels": role_labels(db),
            "demo_accounts": [{"email": e, "name": n, "role": r.value} for e, n, r in DEMO_USERS] if s.demo else [],
            "demo_password": DEMO_PASSWORD if s.demo else None}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    key = f"{body.email.lower()}|{_ip(request)}"
    throttle.check(key)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if not user or not verify_password(body.password, user.password_hash):
        throttle.fail(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    # the password was right, so it's safe to say why they can't get in
    if not user.approved:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account request is waiting for an administrator's approval.")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has been deactivated. Ask an administrator.")
    if body.admin and user.role != Role.admin.value:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This sign-in is for administrators. Use the regular sign-in page.")
    throttle.reset(key)
    user.last_login_at = utcnow()
    user.reset_requested_at = None
    db.commit()
    set_session(response, user)
    return {"user": user_out(user)}


@router.post("/auth/guest")
def guest_session(response: Response, db: Session = Depends(get_db)):
    """Look around without an account: view only, with personal details removed (see guest.py)."""
    if not guest.allowed(db):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Guest access is turned off. Sign in or request an account.")
    response.set_cookie(COOKIE, create_guest_token(), max_age=guest.GUEST_MINUTES * 60, httponly=True,
                        samesite="lax", secure=get_settings().cookie_secure, path="/")
    return {"user": user_out(guest.guest_user())}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/logout-everywhere")
def logout_everywhere(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """End every session of this account (other browsers, devices, scripts)."""
    if is_demo_account(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts are shared, so they can't sign out everywhere.")
    user.token_version = (user.token_version or 0) + 1
    audit.record(db, "user.logout_all", "user", user.email, f"{user.email} signed out everywhere", user=user)
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return {"user": user_out(user)}


@router.patch("/auth/me")
def update_profile(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Change your own display name."""
    if is_demo_account(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts are shared, so their names can't be changed.")
    before, user.name = user.name, body.name.strip()
    if before != user.name:
        audit.record(db, "user.rename", "user", user.email, f"{user.email} renamed themselves: {before} → {user.name}", user=user)
        emit(db, "users")
    db.commit()
    return {"user": user_out(user)}


@router.post("/auth/token")
def token(user: User = Depends(current_user)):
    """A bearer token for scripts and devices (cameras, robot fleet managers)."""
    return {"access_token": create_token(user), "token_type": "bearer",
            "expires_in": get_settings().access_token_minutes * 60}


@router.post("/auth/password")
def change_password(body: PasswordChangeIn, response: Response, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if is_demo_account(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo account passwords can't be changed.")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect.")
    user.password_hash = hash_password(body.new_password)
    user.token_version = (user.token_version or 0) + 1  # other sessions end; this one gets a fresh cookie
    audit.record(db, "user.password", "user", user.email, f"{user.email} changed their password", user=user)
    db.commit()
    set_session(response, user)
    return {"ok": True}


# --- sign-up requests, forgotten passwords, one-time links ------------------------------------
@router.post("/auth/signup", status_code=202)
def signup(body: SignupIn, request: Request, db: Session = Depends(get_db)):
    """Request an account. It can't sign in until an administrator approves it and picks a role."""
    if not auth_settings(db)["allow_signup"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account requests are turned off. Ask an administrator to add you.")
    key = f"signup|{_ip(request)}"
    throttle.check(key)
    throttle.fail(key)  # every request counts toward a per-address limit
    email = body.email.lower()
    if not db.scalar(select(User).where(func.lower(User.email) == email)):
        db.add(User(email=email, name=body.name, role=Role.viewer.value, password_hash=hash_password(body.password),
                    approved=False, is_active=False))
        audit.record(db, "user.signup", "user", email, f"{body.name} ({email}) requested an account"
                     + (f": {body.note}" if body.note else ""), actor="system", level="warning")
        emit(db, "users")
        db.commit()
        email_admins(db, f"Account request from {body.name}",
                     f"{body.name} ({email}) asked for an account on Warehouse Control."
                     + (f"\n\nThey said: {body.note}" if body.note else "") + "\n\nApprove or decline it on the Users page.",
                     "/users", request)
    # same answer whether or not the email exists, so this can't be used to find accounts
    return {"ok": True, "message": "Request sent. An administrator will review it; you can sign in once it's approved."}


@router.post("/auth/forgot", status_code=202)
def forgot(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Flag the account for a password reset; administrators see it on the Users page."""
    key = f"forgot|{_ip(request)}"
    throttle.check(key)
    throttle.fail(key)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user and user.approved and user.is_active and not is_demo_account(user):
        user.reset_requested_at = utcnow()
        audit.record(db, "user.reset_requested", "user", user.email, f"{user.email} asked for a password reset",
                     actor="system", level="warning")
        emit(db, "users")
        db.commit()
        if email.configured() and not is_demo_account(user):
            # with email set up, the person gets their reset link straight away; admins are told
            link = make_link(db, request, user, "reset", None)
            db.commit()
            email_link(user, link, None)
        else:
            email_admins(db, f"Password reset requested by {user.name}",
                         f"{user.name} ({user.email}) asked for a password reset. Create a reset link for them on the Users page.",
                         "/users", request)
    return {"ok": True, "message": "If that email has an account, a reset link is on its way (or an administrator will send you one)."}


@router.get("/auth/link")
def link_info(token: str = Query(min_length=20, max_length=200), db: Session = Depends(get_db)):
    """Who a one-time link is for, so the page can greet them."""
    row = find_link(db, token)
    if not row:
        raise HTTPException(404, "This link has expired or was already used. Ask an administrator for a new one.")
    return {"kind": row.kind, "email": row.user.email, "name": row.user.name, "expires_at": iso(row.expires_at)}


@router.post("/auth/link")
def redeem_link(body: RedeemIn, response: Response, db: Session = Depends(get_db)):
    """Set a password from an invite or reset link, then sign in."""
    row = find_link(db, body.token)
    if not row:
        raise HTTPException(404, "This link has expired or was already used. Ask an administrator for a new one.")
    user = row.user
    if not user.is_active or not user.approved:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is deactivated. Ask an administrator.")
    user.password_hash = hash_password(body.password)
    user.token_version = (user.token_version or 0) + 1
    user.reset_requested_at = None
    user.last_login_at = utcnow()
    row.used_at = utcnow()
    audit.record(db, "user.password_set", "user", user.email,
                 f"{user.email} {'accepted their invitation' if row.kind == 'invite' else 'reset their password'}", user=user)
    db.commit()
    set_session(response, user)
    return {"user": user_out(user)}


# --- user management (admin) --------------------------------------------------------------------
def _guard_demo(admin: User, target: User | None, new_role: str | None = None) -> None:
    if is_demo_account(admin) and ((target is not None and target.role == Role.admin.value and not is_demo_account(target))
                                   or new_role == Role.admin.value):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts can't change or create administrators.")


def _user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")
    return user


@router.get("/users")
def list_users(_: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.approved, User.created_at))]


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, request: Request, admin: User = Depends(require(Role.admin)),
                db: Session = Depends(get_db)):
    """Add someone. With a password, share it with them; without one, you get an invite link."""
    if db.scalar(select(User).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with that email already exists.")
    _guard_demo(admin, None, body.role)
    user = User(email=body.email.lower(), name=body.name, role=body.role,
                password_hash=hash_password(body.password) if body.password else NO_PASSWORD)
    db.add(user)
    db.flush()
    link = None if body.password else make_link(db, request, user, "invite", admin)
    if link:
        link["emailed"] = email_link(user, link, admin)
    audit.record(db, "user.create", "user", user.email,
                 f"{admin.email} {'invited' if link else 'added'} {user.email} as {user.role}", user=admin)
    db.commit()
    return {**user_out(user), "link": link}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    user = _user(db, user_id)
    _guard_demo(admin, user, body.role)
    if user.id == admin.id and (body.role not in (None, Role.admin.value) or body.is_active is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't demote or deactivate your own account.")
    changes = []
    if body.name is not None and body.name != user.name:
        changes.append(f"name → {body.name}")
        user.name = body.name
    if body.role is not None and body.role != user.role:
        changes.append(f"role {user.role} → {body.role}")
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        changes.append("activated" if body.is_active else "deactivated")
        user.is_active = body.is_active
        user.token_version = (user.token_version or 0) + 1
    if body.password:
        user.password_hash = hash_password(body.password)
        user.token_version = (user.token_version or 0) + 1
        user.reset_requested_at = None
        changes.append("password reset")
    if changes:
        audit.record(db, "user.update", "user", user.email, f"{admin.email} updated {user.email}: {', '.join(changes)}",
                     user=admin)
    db.commit()
    return user_out(user)


@router.post("/users/{user_id}/link")
def user_link(user_id: int, request: Request, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    """A one-time link for this person: an invitation if they've never set a password, else a reset."""
    user = _user(db, user_id)
    _guard_demo(admin, user)
    if is_demo_account(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts use the shared demo password.")
    if not user.approved:
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve the account request first.")
    kind = "reset" if user.has_password else "invite"
    link = make_link(db, request, user, kind, admin)
    link["emailed"] = email_link(user, link, admin)
    audit.record(db, f"user.{kind}_link", "user", user.email,
                 f"{admin.email} created {'an invite' if kind == 'invite' else 'a password reset'} link for {user.email}",
                 user=admin)
    db.commit()
    return link


@router.post("/users/{user_id}/approve")
def approve_user(user_id: int, body: ApproveIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    user = _user(db, user_id)
    if user.approved:
        raise HTTPException(status.HTTP_409_CONFLICT, "This account is already approved.")
    _guard_demo(admin, None, body.role)
    user.approved, user.is_active, user.role = True, True, body.role
    audit.record(db, "user.approve", "user", user.email, f"{admin.email} approved {user.email} as {body.role}", user=admin)
    db.commit()
    return user_out(user)


@router.post("/users/{user_id}/decline")
def decline_user(user_id: int, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    user = _user(db, user_id)
    if user.approved:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only pending requests can be declined; deactivate accounts instead.")
    email = user.email
    db.delete(user)
    audit.record(db, "user.decline", "user", email, f"{admin.email} declined the account request from {email}", user=admin)
    db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/sign-out")
def sign_out_user(user_id: int, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    """End all of this person's sessions (lost laptop, shared device)."""
    user = _user(db, user_id)
    _guard_demo(admin, user)
    if is_demo_account(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts are shared, so they can't be signed out.")
    user.token_version = (user.token_version or 0) + 1
    audit.record(db, "user.sign_out", "user", user.email, f"{admin.email} signed {user.email} out everywhere", user=admin)
    db.commit()
    return {"ok": True}


@router.get("/settings/auth")
def get_auth_settings(_: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    return auth_settings(db)


@router.patch("/settings/auth")
def update_auth_settings(body: AuthSettingsIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    if is_demo_account(admin):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts can't change sign-in settings.")
    merged = {**auth_settings(db), **body.model_dump(exclude_none=True)}
    row = db.get(SystemSetting, AUTH_SETTINGS_KEY)
    if row is None:
        db.add(SystemSetting(key=AUTH_SETTINGS_KEY, value=merged))
    else:
        row.value = merged
    audit.record(db, "settings.auth", "settings", AUTH_SETTINGS_KEY,
                 f"{admin.email} updated sign-in settings: account requests {'on' if merged['allow_signup'] else 'off'}, "
                 f"guest access {'on' if merged['allow_guest'] else 'off'}, "
                 f"daily summary {'on' if merged.get('daily_summary', True) else 'off'}", user=admin)
    db.commit()
    return merged


@router.get("/settings/roles")
def get_role_labels(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return role_labels(db)


@router.patch("/settings/roles")
def update_role_labels(body: RoleLabelsIn, admin: User = Depends(require(Role.admin)), db: Session = Depends(get_db)):
    """Rename the roles people see. Permissions don't change."""
    if is_demo_account(admin):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo accounts can't rename roles.")
    before = role_labels(db)
    try:
        after = set_role_labels(db, body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    changed = [f"{before[k]} → {after[k]}" for k in after if before[k] != after[k]]
    if changed:
        audit.record(db, "settings.roles", "settings", "role_labels", f"{admin.email} renamed roles: {', '.join(changed)}",
                     user=admin)
        emit(db, "settings")
    db.commit()
    return after


@router.get("/settings/email")
def email_status(_: User = Depends(require(Role.admin))):
    s = get_settings()
    return {"configured": email.configured(), "from": s.email_from, "public_url": s.public_url}


@router.post("/settings/email/test")
def email_test(admin: User = Depends(require(Role.admin))):
    if not email.configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email isn't set up yet: add WMS_EMAIL_API_KEY and WMS_EMAIL_FROM in Render.")
    ok = email.send(admin.email, "Warehouse Control test email", f"Hi {admin.name},\n\nEmail is working. Invites, reset links "
                    "and the daily summary will be sent from this address.")
    if not ok:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The email service refused the message. Check the API key and that the sender domain is verified in Resend.")
    return {"sent_to": admin.email}
