from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

INSTRUMENT_TYPES = ("CREDIT_CARD", "DEBIT_CARD", "UPI", "NETBANKING", "WALLET", "OTHER")


@dataclass
class NormalizedEmail:
    provider_message_id: str
    internet_message_id: str | None
    folder: str | None
    from_address: str
    from_name: str | None
    to_header: str | None
    subject: str
    received_at: datetime
    body_text: str
    body_hash: str
    raw_mime: bytes | None = None


@dataclass
class SenderInfo:
    bank: str
    kind: str  # bank | card | upi_app | wallet | unknown
    matched: str


@dataclass
class ParsedTxn:
    amount: Decimal
    direction: str  # debit | credit
    txn_datetime: datetime
    currency: str = "INR"
    instrument_type: str = "OTHER"
    bank_name: str | None = None
    account_last4: str | None = None
    card_last4: str | None = None
    card_network: str | None = None
    upi_vpa: str | None = None
    upi_app: str | None = None
    reference_no: str | None = None
    merchant_raw: str | None = None
    balance_after: Decimal | None = None
    description: str | None = None
    is_reversal: bool = False
    parser_name: str = "generic"
    confidence: float = 0.0
    extras: dict = field(default_factory=dict)

    @property
    def last4(self) -> str | None:
        return self.card_last4 or self.account_last4


@dataclass
class ExtractResult:
    status: str  # parsed | ignored | needs_review | llm_pending
    txn: ParsedTxn | None = None
    reason: str | None = None
