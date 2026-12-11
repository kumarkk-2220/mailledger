from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import COOKIE, current_user, login_limiter
from app.api.schemas import LoginIn, PasswordIn, ProfileIn, RegisterIn, TotpIn, UserOut
from app.categorization.pipeline import seed_user_categories
from app.core.config import get_settings
from app.core.security import (
    create_token, decrypt_json, encrypt_json, hash_password, new_totp_secret, totp_uri, verify_password, verify_totp,
)
from app.db.models import User, utcnow
from app.db.session import get_db
from app.sync.orchestrator import enqueue_sync

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(resp: Response, user: User) -> None:
    s = get_settings().security
    resp.set_cookie(COOKIE, create_token(user.id), httponly=True, secure=s.cookie_secure, samesite="lax",
                    max_age=s.jwt_ttl_hours * 3600, path="/")


@router.get("/status")
def auth_status(db: Session = Depends(get_db)):
    st = get_settings()
    has_users = bool(db.scalar(select(func.count()).select_from(User)))
    return {
        "has_users": has_users,
        "registration_open": (not has_users) or st.security.allow_registration,
        "providers": {
            "gmail": st.providers.gmail.enabled and bool(st.providers.gmail.client_id),
            "outlook": st.providers.outlook.enabled and bool(st.providers.outlook.client_id),
            "imap": st.providers.imap.enabled,
        },
        "imap_presets": st.providers.imap.presets,
        "app_name": st.app.name,
    }


@router.post("/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, response: Response, db: Session = Depends(get_db)):
    st = get_settings()
    has_users = bool(db.scalar(select(func.count()).select_from(User)))
    if has_users and not st.security.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed")
    if db.scalar(select(User).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    user = User(email=body.email.lower(), password_hash=hash_password(body.password),
                display_name=body.display_name or body.email.split("@")[0], full_name=body.full_name,
                name_aliases=[], is_admin=not has_users, settings={})
    db.add(user)
    db.flush()
    seed_user_categories(db, user, st)
    db.commit()
    _set_cookie(response, user)
    return user


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    st = get_settings()
    login_limiter.check(request.client.host if request.client else "unknown", st.security.login_rate_limit_per_minute)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if user.totp_enabled:
        secret = decrypt_json(user.totp_secret_enc)["secret"] if user.totp_secret_enc else ""
        if not body.totp:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"totp_required": True})
        if not verify_totp(secret, body.totp):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid authenticator code")
    user.last_login_at = utcnow()
    db.commit()
    if st.sync.sync_on_login and user.mail_accounts:
        enqueue_sync(db, user.id, "login")  # reconcile on every login
    _set_cookie(response, user)
    return user


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_profile(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.display_name is not None:
        user.display_name = body.display_name.strip() or None
    if body.full_name is not None:
        user.full_name = body.full_name.strip() or None
    if body.name_aliases is not None:
        user.name_aliases = sorted({a.strip() for a in body.name_aliases if a.strip()})
    db.commit()
    return user


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is wrong")
    user.password_hash = hash_password(body.new_password)
    db.commit()


@router.post("/totp/setup")
def totp_setup(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.totp_enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Two-factor login is already enabled")
    secret = new_totp_secret()
    user.totp_secret_enc = encrypt_json({"secret": secret})
    db.commit()
    return {"secret": secret, "otpauth_uri": totp_uri(secret, user.email, get_settings().app.name)}


@router.post("/totp/enable", status_code=204)
def totp_enable(body: TotpIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    secret = decrypt_json(user.totp_secret_enc)["secret"] if user.totp_secret_enc else ""
    if not verify_totp(secret, body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.totp_enabled = True
    db.commit()


@router.post("/totp/disable", status_code=204)
def totp_disable(body: TotpIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    secret = decrypt_json(user.totp_secret_enc)["secret"] if user.totp_secret_enc else ""
    if user.totp_enabled and not verify_totp(secret, body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.totp_enabled, user.totp_secret_enc = False, None
    db.commit()
