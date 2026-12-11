"""Prompted LLM tasks: structured transaction extraction and category classification."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.llm.client import LlmClient, LlmError
from app.parsing.common import parse_amount, parse_txn_datetime
from app.parsing.types import INSTRUMENT_TYPES, NormalizedEmail, ParsedTxn, SenderInfo

# ------------------------------------------------------------------ extraction
EXTRACT_SYSTEM = (
    "You extract a single financial transaction from a bank/UPI/card alert email. "
    "Reply ONLY with JSON matching the schema. Use null for unknown fields. "
    "is_transaction=false for OTPs, statements, offers, reminders or future/scheduled debits. "
    "Never invent numbers that are not in the email. Card/account numbers: last 4 digits only."
)

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "is_transaction": {"type": "boolean"},
        "amount": {"type": ["number", "null"]},
        "currency": {"type": ["string", "null"]},
        "direction": {"type": ["string", "null"], "enum": ["debit", "credit", None]},
        "date": {"type": ["string", "null"], "description": "as written in the email"},
        "time": {"type": ["string", "null"]},
        "instrument_type": {"type": ["string", "null"], "enum": [*INSTRUMENT_TYPES, None]},
        "card_last4": {"type": ["string", "null"]},
        "account_last4": {"type": ["string", "null"]},
        "upi_vpa": {"type": ["string", "null"]},
        "reference_no": {"type": ["string", "null"]},
        "merchant": {"type": ["string", "null"]},
        "available_balance": {"type": ["number", "null"]},
        "description": {"type": ["string", "null"], "description": "the sentence describing the transaction"},
    },
    "required": ["is_transaction", "amount", "direction"],
}


class _Extracted(BaseModel):
    is_transaction: bool
    amount: float | None = None
    currency: str | None = None
    direction: str | None = None
    date: str | None = None
    time: str | None = None
    instrument_type: str | None = None
    card_last4: str | None = Field(None, max_length=8)
    account_last4: str | None = Field(None, max_length=8)
    upi_vpa: str | None = None
    reference_no: str | None = None
    merchant: str | None = None
    available_balance: float | None = None
    description: str | None = None


def llm_extract(
    client: LlmClient, email: NormalizedEmail, sender: SenderInfo | None, tz: str, dayfirst: bool
) -> ParsedTxn | None:
    """Return a ParsedTxn, or None when the LLM says it is not a transaction. Raises LlmError."""
    prompt = f"From: {email.from_address}\nSubject: {email.subject}\n\n{email.body_text[:3500]}"
    data, _ = client.chat_json(EXTRACT_SYSTEM, prompt, EXTRACT_SCHEMA)
    try:
        x = _Extracted.model_validate(data)
    except ValidationError as exc:
        raise LlmError(f"LLM extraction failed validation: {exc}") from exc
    if not x.is_transaction or not x.amount or x.direction not in ("debit", "credit"):
        return None
    amount = parse_amount(str(x.amount))
    # anti-hallucination: the amount must literally appear in the email
    if amount is None or not _amount_in_text(amount, email.body_text):
        raise LlmError("LLM amount not found in email body")
    last4 = lambda v: (v or "")[-4:] or None  # noqa: E731
    return ParsedTxn(
        amount=amount,
        direction=x.direction,
        txn_datetime=parse_txn_datetime(x.date, x.time, email.received_at, tz, dayfirst),
        currency=(x.currency or "INR")[:3].upper(),
        instrument_type=x.instrument_type if x.instrument_type in INSTRUMENT_TYPES else "OTHER",
        bank_name=sender.bank if sender else None,
        account_last4=last4(x.account_last4),
        card_last4=last4(x.card_last4),
        upi_vpa=x.upi_vpa,
        reference_no=x.reference_no,
        merchant_raw=x.merchant,
        balance_after=parse_amount(str(x.available_balance)) if x.available_balance else None,
        description=x.description,
        parser_name=f"llm:{client.model}",
        confidence=0.7,
    )


def _amount_in_text(amount, text: str) -> bool:
    plain = text.replace(",", "")
    whole = f"{amount:.2f}"
    return whole in plain or whole.rstrip("0").rstrip(".") in plain or str(int(amount)) in plain


# ------------------------------------------------------------------ classification
CLASSIFY_SYSTEM = (
    "You categorize personal bank transactions. Choose exactly one category from the provided list, "
    "or \"Unassigned\" if none clearly fits. Reply ONLY with JSON: "
    '{"category": "<name from list or Unassigned>", "confidence": <0..1>}.'
)


@dataclass
class ClassifyResult:
    category: str | None
    confidence: float
    latency: float


def llm_classify(client: LlmClient, categories: list[tuple[str, list[str]]], txn_text: str) -> ClassifyResult:
    names = [c for c, _ in categories]
    lines = "\n".join(f"- {name}" + (f" (e.g. {', '.join(h[:6])})" if h else "") for name, h in categories)
    schema = {
        "type": "object",
        "properties": {"category": {"type": "string", "enum": [*names, "Unassigned"]}, "confidence": {"type": "number"}},
        "required": ["category", "confidence"],
    }
    data, latency = client.chat_json(CLASSIFY_SYSTEM, f"Categories:\n{lines}\n\nTransaction:\n{txn_text}", schema)
    cat = str(data.get("category", "")).strip()
    try:
        conf = float(data.get("confidence", 0))
    except (TypeError, ValueError):
        conf = 0.0
    match = next((n for n in names if n.lower() == cat.lower()), None)
    return ClassifyResult(match, max(0.0, min(conf, 1.0)), latency)
