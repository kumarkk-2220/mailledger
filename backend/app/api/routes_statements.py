"""Manual, on-demand statement import (never scheduled).

POST   /api/statements/preview        upload (JSON + base64, so the JSON-only CSRF guard still applies) -> preview
GET    /api/statements                history
GET    /api/statements/{id}           preview / result with rows
PATCH  /api/statements/{id}           correct bank / account vs card / last 4 -> re-match
POST   /api/statements/{id}/commit    write it (rows the user un-ticked are skipped)
POST   /api/statements/{id}/undo      remove what the import added
DELETE /api/statements/{id}           discard a preview (or an undone import)
"""
from __future__ import annotations

import base64
import binascii
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RateLimiter, current_user, user_settings
from app.api.schemas import (
    MatchedTxnOut, StatementCommitIn, StatementContextIn, StatementDetailOut, StatementImportOut, StatementRowOut,
    StatementUploadIn,
)
from app.core.config import Settings
from app.db.models import StatementImport, Transaction, User
from app.db.session import get_db
from app.statements.service import StatementService
from app.statements.types import StatementError

router = APIRouter(prefix="/api/statements", tags=["statements"])
log = logging.getLogger(__name__)
upload_limiter = RateLimiter()  # wrong-password guessing + CPU protection


def _fail(e: StatementError) -> HTTPException:
    code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE if e.code == "too_large" else status.HTTP_422_UNPROCESSABLE_ENTITY
    return HTTPException(code, {"code": e.code, "message": e.message})


def _own(db: Session, user: User, import_id: int) -> StatementImport:
    imp = db.get(StatementImport, import_id)
    if imp is None or imp.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Statement not found")
    return imp


def _detail(db: Session, imp: StatementImport) -> StatementDetailOut:
    out = StatementDetailOut.model_validate(imp)
    ids = {r.match_transaction_id for r in imp.rows if r.match_transaction_id}
    txns = {t.id: t for t in db.scalars(select(Transaction).where(Transaction.id.in_(ids)))} if ids else {}
    rows = []
    for r in imp.rows:
        ro = StatementRowOut.model_validate(r)
        t = txns.get(r.match_transaction_id)
        ro.match = MatchedTxnOut.model_validate(t) if t else None
        rows.append(ro)
    out.rows = rows
    return out


@router.post("/preview", response_model=StatementDetailOut, status_code=status.HTTP_201_CREATED)
def preview(body: StatementUploadIn, user: User = Depends(current_user), st: Settings = Depends(user_settings),
            db: Session = Depends(get_db)):
    upload_limiter.check(f"stmt:{user.id}", 20)
    if len(body.content_base64) > (st.statements.max_file_mb * 1024 * 1024 * 4) // 3 + 1024:
        raise _fail(StatementError("too_large", f"The file is larger than {st.statements.max_file_mb} MB."))
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "content_base64 is not valid base64") from None
    try:  # the file and its password live only in this request's memory; neither is stored
        imp = StatementService(db, user, st).preview(body.file_name, data, body.password)
    except StatementError as e:
        db.rollback()
        raise _fail(e) from None
    db.commit()
    db.refresh(imp)
    log.info("statement preview user=%s import=%s rows=%s engine=%s", user.id, imp.id, len(imp.rows), imp.engine)
    return _detail(db, imp)


@router.get("", response_model=list[StatementImportOut])
def list_imports(user: User = Depends(current_user), st: Settings = Depends(user_settings),
                 db: Session = Depends(get_db)):
    StatementService(db, user, st).purge_expired()
    db.commit()
    return db.scalars(select(StatementImport).where(StatementImport.user_id == user.id)
                      .order_by(StatementImport.created_at.desc()).limit(200)).all()


@router.get("/{import_id}", response_model=StatementDetailOut)
def get_import(import_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _detail(db, _own(db, user, import_id))


@router.patch("/{import_id}", response_model=StatementDetailOut)
def update_import(import_id: int, body: StatementContextIn, user: User = Depends(current_user),
                  st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    imp = _own(db, user, import_id)
    try:
        StatementService(db, user, st).update_context(imp, body.bank_name, body.statement_kind, body.last4,
                                                      body.instrument_id)
    except StatementError as e:
        db.rollback()
        raise _fail(e) from None
    db.commit()
    db.refresh(imp)
    return _detail(db, imp)


@router.post("/{import_id}/commit", response_model=StatementDetailOut)
def commit_import(import_id: int, body: StatementCommitIn, user: User = Depends(current_user),
                  st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    imp = _own(db, user, import_id)
    try:
        StatementService(db, user, st).commit(imp, set(body.exclude_row_ids))
    except StatementError as e:
        db.rollback()
        raise _fail(e) from None
    db.commit()
    db.refresh(imp)
    return _detail(db, imp)


@router.post("/{import_id}/undo", response_model=StatementDetailOut)
def undo_import(import_id: int, user: User = Depends(current_user), st: Settings = Depends(user_settings),
                db: Session = Depends(get_db)):
    imp = _own(db, user, import_id)
    try:
        StatementService(db, user, st).undo(imp)
    except StatementError as e:
        db.rollback()
        raise _fail(e) from None
    db.commit()
    db.refresh(imp)
    return _detail(db, imp)


@router.delete("/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import(import_id: int, user: User = Depends(current_user), st: Settings = Depends(user_settings),
                  db: Session = Depends(get_db)):
    imp = _own(db, user, import_id)
    try:
        StatementService(db, user, st).discard(imp)
    except StatementError as e:
        raise _fail(e) from None
    db.commit()
