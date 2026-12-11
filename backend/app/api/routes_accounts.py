from __future__ import annotations

from datetime import timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, user_settings
from app.api.schemas import AccountOut, AccountPatch, ImapAccountIn
from app.connectors import oauth
from app.connectors.base import AuthError, ConnectorError
from app.connectors.gmail import GmailConnector
from app.connectors.graph import GraphConnector
from app.connectors.imap import ImapConnector
from app.core.config import Settings, get_settings
from app.core.security import create_token, decode_token, encrypt_json
from app.db.models import MailAccount, User
from app.db.session import get_db
from app.sync.orchestrator import enqueue_sync

router = APIRouter(prefix="/api", tags=["mailboxes"])


def _own(db: Session, user: User, account_id: int) -> MailAccount:
    acc = db.get(MailAccount, account_id)
    if acc is None or acc.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mailbox not found")
    return acc


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(MailAccount).where(MailAccount.user_id == user.id).order_by(MailAccount.id)).all()


@router.post("/accounts/imap", response_model=AccountOut, status_code=201)
def add_imap(body: ImapAccountIn, user: User = Depends(current_user), st: Settings = Depends(user_settings),
             db: Session = Depends(get_db)):
    if not st.providers.imap.enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "IMAP is disabled")
    preset = st.providers.imap.presets.get(body.preset or "", {})
    host, port = body.host or preset.get("host"), body.port or preset.get("port", 993)
    if not host:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "IMAP host is required (or choose a preset)")
    conn = ImapConnector(host, port, body.email, body.app_password, st.providers.imap.timeout_seconds)
    try:
        with conn:
            conn.account_email()
            conn.folders()
    except AuthError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Login failed - check the app password. {exc}") from exc
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    provider = body.preset if body.preset in ("gmail", "yahoo") else "imap"
    acc = _upsert(db, user, provider, "app_password", body.email.lower(),
                  {"username": body.email, "password": body.app_password}, body.label or f"{body.email}")
    acc.imap_host, acc.imap_port = host, port
    acc.sync_cursor = acc.sync_cursor or {}
    db.commit()
    enqueue_sync(db, user.id, "manual", acc.id)
    return acc


def _upsert(db: Session, user: User, provider: str, auth_type: str, email: str, creds: dict, label: str | None):
    acc = db.scalar(select(MailAccount).where(MailAccount.user_id == user.id, MailAccount.provider == provider,
                                              MailAccount.email_address == email))
    if acc is None:
        acc = MailAccount(user_id=user.id, provider=provider, auth_type=auth_type, email_address=email,
                          credentials_enc=encrypt_json(creds), sync_cursor={}, label=label)
        db.add(acc)
    else:
        acc.credentials_enc, acc.auth_type = encrypt_json(creds), auth_type
        acc.status, acc.last_error, acc.consecutive_failures, acc.enabled = "active", None, 0, True
    db.flush()
    return acc


# ------------------------------------------------------------------ OAuth
@router.get("/oauth/{provider}/start")
def oauth_start(provider: str, user: User = Depends(current_user)):
    st = get_settings()
    cfg = {"gmail": st.providers.gmail, "outlook": st.providers.outlook}.get(provider)
    if cfg is None or not cfg.enabled or not cfg.client_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{provider} OAuth is not configured on this server")
    state = create_token(user.id, purpose="oauth", ttl=timedelta(minutes=10), prv=provider)
    return {"url": oauth.authorization_url(st, provider, state)}


@router.get("/oauth/{provider}/callback")
def oauth_callback(provider: str, code: str | None = None, state: str | None = None, error: str | None = None,
                   db: Session = Depends(get_db)):
    st = get_settings()
    base = st.app.base_url.rstrip("/")
    payload = decode_token(state or "", purpose="oauth")
    if error or not code or not payload or payload.get("prv") != provider:
        msg = error or "invalid or expired state"
        return RedirectResponse(f"{base}/settings?tab=mailboxes&error={quote(msg)}")
    user = db.get(User, int(payload["sub"]))
    try:
        creds = oauth.exchange_code(st, provider, code)
        tokens = oauth.TokenHolder(st, provider, creds)
        connector = GmailConnector(tokens) if provider == "gmail" else GraphConnector(tokens)
        with connector:
            email = connector.account_email().lower()
    except (AuthError, ConnectorError) as exc:
        return RedirectResponse(f"{base}/settings?tab=mailboxes&error={quote(str(exc)[:200])}")
    acc = _upsert(db, user, provider, "oauth", email, tokens.creds, email)
    db.commit()
    enqueue_sync(db, user.id, "manual", acc.id)
    return RedirectResponse(f"{base}/settings?tab=mailboxes&connected={quote(email)}")


# ------------------------------------------------------------------ manage
@router.patch("/accounts/{account_id}", response_model=AccountOut)
def patch_account(account_id: int, body: AccountPatch, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    acc = _own(db, user, account_id)
    if body.enabled is not None:
        acc.enabled = body.enabled
    if body.label is not None:
        acc.label = body.label.strip() or None
    db.commit()
    return acc


@router.delete("/accounts/{account_id}", status_code=204)
def delete_account(account_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Removes the mailbox and its stored emails; transactions already extracted are kept."""
    db.delete(_own(db, user, account_id))
    db.commit()


@router.post("/accounts/{account_id}/sync", status_code=202)
def sync_account(account_id: int, full: bool = False, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    acc = _own(db, user, account_id)
    if full:  # forget the cursor -> re-scan the whole backfill window (known mails are still skipped)
        acc.sync_cursor = {}
        db.commit()
    job = enqueue_sync(db, user.id, "manual", acc.id)
    return {"job_id": job.id}


@router.post("/sync", status_code=202)
def sync_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    job = enqueue_sync(db, user.id, "manual")
    return {"job_id": job.id}
