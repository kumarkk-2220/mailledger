from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ auth
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    display_name: str | None = None
    full_name: str | None = Field(None, description="Your name as banks write it, e.g. 'Kambaloori Prasanna Kumar'")


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    totp: str | None = None


class ProfileIn(BaseModel):
    display_name: str | None = None
    full_name: str | None = None
    name_aliases: list[str] | None = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=200)


class TotpIn(BaseModel):
    code: str


class UserOut(ORM):
    id: int
    email: str
    display_name: str | None
    full_name: str | None
    name_aliases: list[str]
    is_admin: bool
    totp_enabled: bool
    data_version: int


# ------------------------------------------------------------------ mailboxes
class ImapAccountIn(BaseModel):
    email: EmailStr
    app_password: str = Field(min_length=4)
    preset: str | None = Field(None, description="yahoo | gmail | aol | zoho | icloud")
    host: str | None = None
    port: int | None = 993
    label: str | None = None


class AccountPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = None


class AccountOut(ORM):
    id: int
    provider: str
    auth_type: str
    email_address: str
    label: str | None
    status: str
    last_error: str | None
    enabled: bool
    last_synced_at: datetime | None
    next_sync_at: datetime | None


# ------------------------------------------------------------------ transactions
class TransactionOut(ORM):
    id: int
    txn_datetime: datetime
    direction: str
    amount: Decimal
    currency: str
    instrument_type: str
    instrument_id: int | None
    bank_name: str | None
    account_last4: str | None
    card_last4: str | None
    card_network: str | None
    upi_vpa: str | None
    upi_app: str | None
    reference_no: str | None
    merchant_raw: str | None
    merchant_normalized: str | None
    balance_after: Decimal | None
    email_description: str | None
    user_notes: str | None
    category_id: int | None
    auto_category_id: int | None
    auto_category_source: str
    auto_confidence: float | None
    user_category_id: int | None
    is_unassigned: bool
    needs_llm_category: bool
    ownership_status: str
    parser_name: str | None
    parser_confidence: float | None
    source_count: int
    is_reversal: bool
    excluded: bool
    mail_account_id: int | None
    origin: str
    time_known: bool
    statement_verified: bool
    statement_import_id: int | None


class SourceEmailOut(ORM):
    id: int
    folder: str | None
    from_address: str | None
    subject: str | None
    received_at: datetime | None
    parse_status: str
    addressee_name: str | None
    ownership_status: str | None


class StatementSourceOut(BaseModel):
    import_id: int
    file_name: str
    imported_at: datetime | None
    txn_date: date
    description: str
    amount: Decimal
    balance: Decimal | None
    page: int | None
    action: str | None


class TransactionDetail(TransactionOut):
    email_subject: str | None
    email_from: str | None
    email_body_text: str | None
    email_received_at: datetime | None
    sources: list[SourceEmailOut] = []
    statement_sources: list[StatementSourceOut] = []


class TransactionPatch(BaseModel):
    category_id: int | None = Field(None, description="0 clears the user category (back to automatic)")
    apply_to_merchant: bool = False
    user_notes: str | None = None
    excluded: bool | None = None


class BulkPatch(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    category_id: int
    apply_to_merchant: bool = False


class Page(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int


# ------------------------------------------------------------------ categories & rules
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field("expense", pattern="^(expense|income|transfer)$")
    color: str | None = Field(None, pattern="^#[0-9A-Fa-f]{6}$")
    parent_id: int | None = None
    hints: list[str] = []


class CategoryOut(ORM):
    id: int
    name: str
    kind: str
    color: str | None
    parent_id: int | None
    hints: list[str]
    is_system: bool


class RuleIn(BaseModel):
    field: str = Field("merchant", pattern="^(merchant|description|vpa|sender|any)$")
    match_type: str = Field("contains", pattern="^(contains|equals|regex|word)$")
    pattern: str = Field(min_length=1, max_length=255)
    category_id: int
    priority: int = 100
    enabled: bool = True


class RuleOut(ORM):
    id: int
    field: str
    match_type: str
    pattern: str
    category_id: int
    priority: int
    source: str
    enabled: bool


class AliasIn(BaseModel):
    pattern: str = Field(min_length=1, max_length=255)
    canonical_name: str = Field(min_length=1, max_length=255)


class AliasOut(ORM):
    id: int
    pattern: str
    canonical_name: str


class InstrumentOut(ORM):
    id: int
    bank_name: str
    instrument_type: str
    last4: str
    card_network: str | None
    nickname: str | None
    owner_verified: bool


class InstrumentPatch(BaseModel):
    nickname: str | None = None
    owner_verified: bool | None = None


# ------------------------------------------------------------------ review & jobs
class ReviewEmailOut(ORM):
    id: int
    mail_account_id: int
    folder: str | None
    from_address: str | None
    subject: str | None
    received_at: datetime | None
    parse_status: str
    parse_error: str | None
    addressee_name: str | None
    ownership_status: str | None
    body_text: str | None


class ClaimIn(BaseModel):
    add_name_as_alias: bool = False


class JobAccountOut(ORM):
    mail_account_id: int | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    emails_listed: int
    emails_new: int
    emails_matched: int
    txns_created: int
    txns_updated: int
    duplicates: int
    not_owner: int
    ignored: int
    parse_failures: int
    error: str | None


class JobOut(ORM):
    id: int
    job_type: str
    trigger: str
    user_id: int | None
    mail_account_id: int | None
    status: str
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    error: str | None
    summary: dict[str, Any]
    accounts: list[JobAccountOut] = []


# ------------------------------------------------------------------ statements
class StatementUploadIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=4)
    password: str | None = Field(None, max_length=200, description="Used once to open the file; never stored")


class StatementContextIn(BaseModel):
    bank_name: str | None = Field(None, max_length=120)
    statement_kind: str | None = Field(None, pattern="^(account|credit_card)$")
    last4: str | None = Field(None, pattern=r"^(\d{4})?$")
    instrument_id: int | None = None


class StatementCommitIn(BaseModel):
    exclude_row_ids: list[int] = Field(default_factory=list, max_length=20000)


class MatchedTxnOut(ORM):
    id: int
    txn_datetime: datetime
    time_known: bool
    merchant_normalized: str | None
    email_from: str | None
    origin: str
    instrument_type: str


class StatementRowOut(ORM):
    id: int
    row_index: int
    page: int | None
    txn_date: date
    value_date: date | None
    description: str
    reference_no: str | None
    direction: str
    amount: Decimal
    balance: Decimal | None
    instrument_type: str
    merchant_raw: str | None
    upi_vpa: str | None
    issues: list[str]
    include: bool
    status: str
    match_reason: str | None
    match_transaction_id: int | None
    action: str | None
    transaction_id: int | None
    match: MatchedTxnOut | None = None


class StatementImportOut(ORM):
    id: int
    status: str
    created_at: datetime
    file_name: str
    file_type: str
    file_size: int
    was_encrypted: bool
    page_count: int | None
    engine: str | None
    statement_kind: str
    bank_name: str | None
    last4: str | None
    instrument_id: int | None
    holder_name: str | None
    holder_matches: bool | None
    period_start: date | None
    period_end: date | None
    balance_checked: int
    balance_ok: int
    counts: dict[str, Any]
    warnings: list[str]
    imported_at: datetime | None
    undone_at: datetime | None


class StatementDetailOut(StatementImportOut):
    rows: list[StatementRowOut] = []
