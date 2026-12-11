from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------------------ users
class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(120))
    # Ownership filter: the user's legal/full name + any variants used by banks
    full_name: Mapped[str | None] = mapped_column(String(200))
    name_aliases: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    data_version: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)  # bumped on data change (SSE)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    mail_accounts: Mapped[list[MailAccount]] = relationship(back_populates="user", cascade="all, delete-orphan")


# ------------------------------------------------------------------ mailboxes
class MailAccount(TimestampMixin, Base):
    __tablename__ = "mail_accounts"
    __table_args__ = (UniqueConstraint("user_id", "provider", "email_address"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # gmail | outlook | imap
    auth_type: Mapped[str] = mapped_column(String(20), nullable=False)  # oauth | app_password
    email_address: Mapped[str] = mapped_column(String(320), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120))
    imap_host: Mapped[str | None] = mapped_column(String(255))
    imap_port: Mapped[int | None] = mapped_column(Integer)
    credentials_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # Fernet-encrypted JSON
    sync_cursor: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|error|auth_required
    last_error: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    user: Mapped[User] = relationship(back_populates="mail_accounts")


class RawEmail(TimestampMixin, Base):
    __tablename__ = "raw_emails"
    __table_args__ = (
        UniqueConstraint("mail_account_id", "provider_message_id"),
        Index("ix_raw_emails_user_msgid", "user_id", "internet_message_id"),
        Index("ix_raw_emails_user_status", "user_id", "parse_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mail_account_id: Mapped[int] = mapped_column(ForeignKey("mail_accounts.id", ondelete="CASCADE"), nullable=False)
    provider_message_id: Mapped[str] = mapped_column(String(512), nullable=False)
    internet_message_id: Mapped[str | None] = mapped_column(String(998))  # RFC Message-ID; stable across folders
    folder: Mapped[str | None] = mapped_column(String(255))
    from_address: Mapped[str | None] = mapped_column(String(320))
    from_name: Mapped[str | None] = mapped_column(String(255))
    to_header: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    body_hash: Mapped[str | None] = mapped_column(String(64))
    body_text: Mapped[str | None] = mapped_column(Text)
    raw_mime: Mapped[bytes | None] = mapped_column(LargeBinary)
    # parsed | ignored | not_owner | needs_review | llm_pending | duplicate | error
    parse_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    parse_error: Mapped[str | None] = mapped_column(Text)
    addressee_name: Mapped[str | None] = mapped_column(String(255))
    ownership_status: Mapped[str | None] = mapped_column(String(20))  # verified|unverified|not_owner
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), index=True)


# ------------------------------------------------------------------ instruments & categories
class Instrument(TimestampMixin, Base):
    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("user_id", "bank_name", "instrument_type", "last4"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    bank_name: Mapped[str] = mapped_column(String(120), nullable=False, default="Unknown")
    instrument_type: Mapped[str] = mapped_column(String(20), nullable=False)
    last4: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    card_network: Mapped[str | None] = mapped_column(String(30))
    nickname: Mapped[str | None] = mapped_column(String(120))
    owner_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="expense", nullable=False)  # expense|income|transfer
    color: Mapped[str | None] = mapped_column(String(9))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    hints: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class CategoryRule(TimestampMixin, Base):
    __tablename__ = "category_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    field: Mapped[str] = mapped_column(String(20), default="merchant", nullable=False)  # merchant|description|vpa|sender|any
    match_type: Mapped[str] = mapped_column(String(20), default="contains", nullable=False)  # contains|equals|regex
    pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)  # lower runs first
    source: Mapped[str] = mapped_column(String(20), default="user", nullable=False)  # user|seed|override
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class MerchantAlias(TimestampMixin, Base):
    __tablename__ = "merchant_aliases"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    pattern: Mapped[str] = mapped_column(String(255), nullable=False)  # case-insensitive substring
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)


# ------------------------------------------------------------------ transactions
class Transaction(TimestampMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key"),
        Index("ix_txn_user_time", "user_id", "txn_datetime"),
        Index("ix_txn_user_category", "user_id", "category_id"),
        Index("ix_txn_user_instrument", "user_id", "instrument_type"),
        Index("ix_txn_user_merchant", "user_id", "merchant_normalized"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mail_account_id: Mapped[int | None] = mapped_column(ForeignKey("mail_accounts.id", ondelete="SET NULL"))
    raw_email_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_emails.id", ondelete="SET NULL", use_alter=True, name="fk_transactions_raw_email_id"))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id", ondelete="SET NULL"))

    txn_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    email_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # debit | credit
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)

    instrument_type: Mapped[str] = mapped_column(String(20), default="OTHER", nullable=False)
    bank_name: Mapped[str | None] = mapped_column(String(120))
    account_last4: Mapped[str | None] = mapped_column(String(8))
    card_last4: Mapped[str | None] = mapped_column(String(8))
    card_network: Mapped[str | None] = mapped_column(String(30))
    upi_vpa: Mapped[str | None] = mapped_column(String(255))
    upi_app: Mapped[str | None] = mapped_column(String(60))
    reference_no: Mapped[str | None] = mapped_column(String(64), index=True)

    merchant_raw: Mapped[str | None] = mapped_column(String(255))
    merchant_normalized: Mapped[str | None] = mapped_column(String(255))
    balance_after: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

    email_subject: Mapped[str | None] = mapped_column(Text)
    email_from: Mapped[str | None] = mapped_column(String(320))
    email_body_text: Mapped[str | None] = mapped_column(Text)
    email_description: Mapped[str | None] = mapped_column(Text)
    user_notes: Mapped[str | None] = mapped_column(Text)

    auto_category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    auto_category_source: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    auto_confidence: Mapped[float | None] = mapped_column(Float)
    user_category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))  # effective
    is_unassigned: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    needs_llm_category: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    ownership_status: Mapped[str] = mapped_column(String(20), default="unverified", nullable=False)
    parser_name: Mapped[str | None] = mapped_column(String(80))
    parser_confidence: Mapped[float | None] = mapped_column(Float)
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    source_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_reversal: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reversal_of_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # user can hide from totals
    # Where the row came from: an email alert, or a statement line that had no matching alert.
    origin: Mapped[str] = mapped_column(String(20), default="email", server_default="email", nullable=False)
    time_known: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    statement_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    statement_import_id: Mapped[int | None] = mapped_column(
        ForeignKey("statement_imports.id", ondelete="SET NULL"), index=True)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    instrument: Mapped[Instrument | None] = relationship()
    category: Mapped[Category | None] = relationship(foreign_keys=[category_id])

    def set_auto_category(self, category_id: int | None, source: str, confidence: float | None) -> None:
        self.auto_category_id = category_id
        self.auto_category_source = source if category_id else "none"
        self.auto_confidence = confidence
        self._refresh_effective()

    def set_user_category(self, category_id: int | None) -> None:
        self.user_category_id = category_id
        self._refresh_effective()

    def _refresh_effective(self) -> None:
        self.category_id = self.user_category_id or self.auto_category_id
        self.is_unassigned = self.category_id is None


class CategoryChange(Base):
    __tablename__ = "category_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    old_category_id: Mapped[int | None] = mapped_column(Integer)
    new_category_id: Mapped[int | None] = mapped_column(Integer)
    applied_to_merchant: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------------------ statements (manual, on-demand import)
class StatementImport(TimestampMixin, Base):
    """One uploaded statement file. The file itself and its password are never stored."""

    __tablename__ = "statement_imports"
    __table_args__ = (Index("ix_statement_imports_user_sha", "user_id", "file_sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="preview", nullable=False)  # preview|imported|undone
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)  # pdf|csv|xlsx|xls
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    was_encrypted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    engine: Mapped[str | None] = mapped_column(String(20))  # table | layout | lines | sheet
    # what the statement is for - detected, then confirmable by the user
    statement_kind: Mapped[str] = mapped_column(String(20), default="account", nullable=False)  # account|credit_card
    bank_name: Mapped[str | None] = mapped_column(String(120))
    last4: Mapped[str | None] = mapped_column(String(8))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id", ondelete="SET NULL"))
    holder_name: Mapped[str | None] = mapped_column(String(200))
    holder_matches: Mapped[bool | None] = mapped_column(Boolean)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    balance_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    balance_ok: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    counts: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    warnings: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    rows: Mapped[list[StatementRow]] = relationship(back_populates="statement", cascade="all, delete-orphan",
                                                    order_by="StatementRow.row_index")


class StatementRow(Base):
    __tablename__ = "statement_rows"
    __table_args__ = (Index("ix_statement_rows_user_fp", "user_id", "fingerprint"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("statement_imports.id", ondelete="CASCADE"), index=True,
                                           nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reference_no: Mapped[str | None] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    instrument_type: Mapped[str] = mapped_column(String(20), default="OTHER", nullable=False)
    card_last4: Mapped[str | None] = mapped_column(String(8))
    merchant_raw: Mapped[str | None] = mapped_column(String(255))
    upi_vpa: Mapped[str | None] = mapped_column(String(255))
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    issues: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    include: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # preview: new | matched (an email alert already has it) | duplicate (an earlier statement has it)
    status: Mapped[str] = mapped_column(String(20), default="new", nullable=False)
    match_transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    match_reason: Mapped[str | None] = mapped_column(String(120))
    # after import: created | merged | duplicate | skipped
    action: Mapped[str | None] = mapped_column(String(20))
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), index=True)

    statement: Mapped[StatementImport] = relationship(back_populates="rows")


# ------------------------------------------------------------------ jobs
class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_runs_status", "status", "requested_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_type: Mapped[str] = mapped_column(String(20), nullable=False)  # sync | categorize | backup
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # scheduled | login | manual | backfill
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mail_account_id: Mapped[int | None] = mapped_column(ForeignKey("mail_accounts.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)  # queued|running|success|partial|failed
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)

    accounts: Mapped[list[JobRunAccount]] = relationship(back_populates="job_run", cascade="all, delete-orphan")


class JobRunAccount(Base):
    __tablename__ = "job_run_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_run_id: Mapped[int] = mapped_column(ForeignKey("job_runs.id", ondelete="CASCADE"), index=True, nullable=False)
    mail_account_id: Mapped[int | None] = mapped_column(ForeignKey("mail_accounts.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emails_listed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    emails_new: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    emails_matched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    txns_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    txns_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    not_owner: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ignored: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    parse_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cursor_before: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    cursor_after: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    error: Mapped[str | None] = mapped_column(Text)

    job_run: Mapped[JobRun] = relationship(back_populates="accounts")
