from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, parse_filters, user_settings
from app.api.schemas import (
    BulkPatch, ClaimIn, Page, ReviewEmailOut, SourceEmailOut, StatementSourceOut, TransactionDetail, TransactionOut,
    TransactionPatch,
)
from app.core.config import Settings
from app.db.models import Category, MailAccount, RawEmail, StatementImport, StatementRow, Transaction, User
from app.db.session import get_db
from app.parsing.pipeline import Extractor
from app.services.analytics import Filters, apply_filters
from app.services.categories import set_user_category
from app.sync.ingest import Ingestor
from app.worker.llm_jobs import _email_from_raw

router = APIRouter(prefix="/api", tags=["transactions"])

_SORTS = {
    "date": Transaction.txn_datetime, "amount": Transaction.amount, "merchant": Transaction.merchant_normalized,
}


def _own_txn(db: Session, user: User, txn_id: int) -> Transaction:
    t = db.get(Transaction, txn_id)
    if t is None or t.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transaction not found")
    return t


def _check_category(db: Session, user: User, category_id: int | None) -> None:
    if category_id:
        c = db.get(Category, category_id)
        if c is None or c.user_id != user.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown category")


@router.get("/transactions", response_model=Page)
def list_transactions(
    f: Filters = Depends(parse_filters),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort: str = "date",
    order: str = "desc",
    user: User = Depends(current_user),
    st: Settings = Depends(user_settings),
    db: Session = Depends(get_db),
):
    f.include_transfers = True  # the ledger shows everything; totals on the dashboard exclude transfers
    base = apply_filters(select(Transaction), user.id, f, st.app.timezone)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    col = _SORTS.get(sort, Transaction.txn_datetime)
    q = base.order_by(col.desc() if order == "desc" else col.asc(), Transaction.id.desc())
    items = db.scalars(q.offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=[TransactionOut.model_validate(t) for t in items], total=total, page=page, page_size=page_size)


@router.get("/transactions/export.csv")
def export_csv(f: Filters = Depends(parse_filters), user: User = Depends(current_user),
               st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    f.include_transfers = True
    cats = {c.id: c.name for c in db.scalars(select(Category).where(Category.user_id == user.id))}
    rows = db.scalars(apply_filters(select(Transaction), user.id, f, st.app.timezone)
                      .order_by(Transaction.txn_datetime)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "direction", "amount", "currency", "instrument", "bank", "card_last4", "account_last4",
                "upi_vpa", "merchant", "category", "category_source", "reference_no", "description", "notes", "source"])
    for t in rows:
        w.writerow([t.txn_datetime.isoformat(), t.direction, t.amount, t.currency, t.instrument_type, t.bank_name,
                    t.card_last4, t.account_last4, t.upi_vpa, t.merchant_normalized,
                    cats.get(t.category_id, "Unassigned"), "user" if t.user_category_id else t.auto_category_source,
                    t.reference_no, t.email_description, t.user_notes,
                    t.origin + ("+statement" if t.statement_verified and t.origin == "email" else "")])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=transactions.csv"})


@router.get("/transactions/{txn_id}", response_model=TransactionDetail)
def get_transaction(txn_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = _own_txn(db, user, txn_id)
    detail = TransactionDetail.model_validate(t)
    detail.sources = [SourceEmailOut.model_validate(r) for r in
                      db.scalars(select(RawEmail).where(RawEmail.transaction_id == t.id).order_by(RawEmail.id))]
    detail.statement_sources = [
        StatementSourceOut(import_id=imp.id, file_name=imp.file_name, imported_at=imp.imported_at, txn_date=r.txn_date,
                           description=r.description, amount=r.amount, balance=r.balance, page=r.page, action=r.action)
        for r, imp in db.execute(
            select(StatementRow, StatementImport).join(StatementImport, StatementImport.id == StatementRow.import_id)
            .where(StatementRow.transaction_id == t.id, StatementImport.status == "imported")
            .order_by(StatementImport.id)).all()
    ]
    return detail


@router.patch("/transactions/{txn_id}", response_model=TransactionOut)
def patch_transaction(txn_id: int, body: TransactionPatch, user: User = Depends(current_user),
                      st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    t = _own_txn(db, user, txn_id)
    fields = body.model_fields_set
    if "category_id" in fields:
        cat = body.category_id or None
        _check_category(db, user, cat)
        set_user_category(db, user, st, t, cat, body.apply_to_merchant)
    if "user_notes" in fields:
        t.user_notes = (body.user_notes or "").strip() or None
    if body.excluded is not None:
        t.excluded = body.excluded
    user.data_version = (user.data_version or 0) + 1
    db.commit()
    return t


@router.post("/transactions/bulk")
def bulk_patch(body: BulkPatch, user: User = Depends(current_user), st: Settings = Depends(user_settings),
               db: Session = Depends(get_db)):
    _check_category(db, user, body.category_id)
    updated = 0
    for t in db.scalars(select(Transaction).where(Transaction.user_id == user.id, Transaction.id.in_(body.ids))):
        updated += 1 + set_user_category(db, user, st, t, body.category_id, body.apply_to_merchant)
    db.commit()
    return {"updated": updated}


# ------------------------------------------------------------------ review queue
@router.get("/review/emails", response_model=list[ReviewEmailOut])
def review_emails(status_: str = Query("needs_review", alias="status"), limit: int = Query(100, le=500),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    statuses = status_.split(",")
    return db.scalars(select(RawEmail).where(RawEmail.user_id == user.id, RawEmail.parse_status.in_(statuses))
                      .order_by(RawEmail.received_at.desc()).limit(limit)).all()


@router.get("/review/counts")
def review_counts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(RawEmail.parse_status, func.count()).where(RawEmail.user_id == user.id)
                      .group_by(RawEmail.parse_status)).all()
    counts = {k: n for k, n in rows}
    counts["unassigned"] = db.scalar(select(func.count()).select_from(Transaction).where(
        Transaction.user_id == user.id, Transaction.category_id.is_(None), Transaction.excluded.is_(False)))
    return counts


@router.post("/review/emails/{raw_id}/claim")
def claim_email(raw_id: int, body: ClaimIn, user: User = Depends(current_user), st: Settings = Depends(user_settings),
                db: Session = Depends(get_db)):
    """'This is mine': ingest an email that was skipped as someone else's / needed review."""
    raw = db.get(RawEmail, raw_id)
    if raw is None or raw.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    if raw.transaction_id:
        return {"status": "already_linked", "transaction_id": raw.transaction_id}
    if body.add_name_as_alias and raw.addressee_name:
        user.name_aliases = sorted({*(user.name_aliases or []), raw.addressee_name.strip()})
    extractor = Extractor(st)
    email = _email_from_raw(raw)
    result = extractor.extract(email, extractor.filter.sender(email.from_address), llm_enabled=False)
    raw.ownership_status = "verified"
    if result.txn is None:
        if st.llm.enabled:
            raw.parse_status, raw.parse_error = "llm_pending", "claimed by user - queued for LLM extraction"
            db.commit()
            return {"status": "llm_pending"}
        raw.parse_status, raw.parse_error = "needs_review", "no transaction could be extracted"
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "No transaction could be extracted from this email")
    account = db.get(MailAccount, raw.mail_account_id)
    outcome = Ingestor(db, user, st, extractor).record(account, raw, email, result.txn, "verified")
    user.data_version = (user.data_version or 0) + 1
    db.commit()
    return {"status": outcome, "transaction_id": raw.transaction_id}


@router.post("/review/emails/{raw_id}/dismiss", status_code=204)
def dismiss_email(raw_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    raw = db.get(RawEmail, raw_id)
    if raw is None or raw.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    raw.parse_status, raw.parse_error = "ignored", "dismissed by user"
    db.commit()
