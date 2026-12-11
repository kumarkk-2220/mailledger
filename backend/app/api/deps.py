from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import date

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings, for_user, get_settings
from app.core.security import decode_token
from app.db.models import User
from app.db.session import get_db
from app.services.analytics import Filters

COOKIE = "ml_session"


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(COOKIE)
    auth = request.headers.get("Authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:]
    payload = decode_token(token) if token else None
    if not payload:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User no longer exists")
    return user


def user_settings(user: User = Depends(current_user)) -> Settings:
    return for_user(get_settings(), user.settings)


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    return user


def parse_filters(
    date_from: date | None = None,
    date_to: date | None = None,
    instrument_type: list[str] = Query(default=[]),
    instrument_id: list[int] = Query(default=[]),
    bank: list[str] = Query(default=[]),
    category_id: list[int] = Query(default=[]),
    mail_account_id: list[int] = Query(default=[]),
    direction: str | None = None,
    q: str | None = None,
    include_transfers: bool = False,
    include_excluded: bool = False,
) -> Filters:
    return Filters(date_from, date_to, instrument_type, instrument_id, bank, category_id, mail_account_id,
                   direction, q, include_transfers, include_excluded)


class RateLimiter:
    """Tiny in-memory sliding-window limiter (single API process is the norm for self-hosting)."""

    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str, per_minute: int) -> None:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts, try again in a minute")
        q.append(now)


login_limiter = RateLimiter()
