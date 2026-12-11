"""Secrets at rest (Fernet), password hashing (Argon2), session tokens (JWT), TOTP."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, MultiFernet

from app.core.config import get_settings, read_secret

_ph = PasswordHasher()


# ---------------------------------------------------------------- encryption
@lru_cache
def _fernet() -> MultiFernet:
    s = get_settings().security
    raw = read_secret(s.fernet_keys, s.fernet_keys_file)
    keys = [k.strip() for k in raw.replace("\n", ",").split(",") if k.strip()]
    if not keys:
        raise RuntimeError(
            "No encryption key configured. Set MAILLEDGER__SECURITY__FERNET_KEYS or the fernet_keys Docker secret."
        )
    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt_json(data: dict[str, Any]) -> bytes:
    return _fernet().encrypt(json.dumps(data).encode())


def decrypt_json(token: bytes) -> dict[str, Any]:
    return json.loads(_fernet().decrypt(bytes(token)).decode())


def rotate(token: bytes) -> bytes:
    """Re-encrypt with the newest key (call after adding a key in front)."""
    return _fernet().rotate(bytes(token))


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


# ---------------------------------------------------------------- JWT
def _jwt_secret() -> str:
    s = get_settings().security
    secret = read_secret(s.jwt_secret, s.jwt_secret_file)
    if not secret:
        raise RuntimeError("No JWT secret configured. Set MAILLEDGER__SECURITY__JWT_SECRET or the jwt_secret secret.")
    return secret


def create_token(user_id: int, purpose: str = "session", ttl: timedelta | None = None, **extra: Any) -> str:
    ttl = ttl or timedelta(hours=get_settings().security.jwt_ttl_hours)
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "pur": purpose, "iat": now, "exp": now + ttl, **extra}
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def decode_token(token: str, purpose: str = "session") -> dict[str, Any] | None:
    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("pur") != purpose:
        return None
    return payload


# ---------------------------------------------------------------- TOTP
def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, username: str, issuer: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def verify_totp(secret: str, code: str) -> bool:
    return bool(secret) and pyotp.TOTP(secret).verify(code.strip(), valid_window=1)
