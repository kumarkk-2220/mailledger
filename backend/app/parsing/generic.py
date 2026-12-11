"""Bank-agnostic regex extractor - the fallback when no template matches."""
from __future__ import annotations

import re

from app.parsing.common import describe, detect_network, parse_amount, parse_txn_datetime
from app.parsing.types import NormalizedEmail, ParsedTxn, SenderInfo

AMOUNT = re.compile(r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
BALANCE_CTX = re.compile(r"(?:avl|avail|available|closing|total)\.?\s*(?:bal(?:ance)?|limit|credit limit)|bal(?:ance)?\s*(?:is|:)|limit", re.I)
DEBIT_WORDS = re.compile(r"\b(debited|spent|paid|sent|withdrawn|withdrawal|purchase|used for|charged|deducted|payment of)\b", re.I)
CREDIT_WORDS = re.compile(r"\b(credited|received|deposited|refund(?:ed)?|reversed|reversal|cashback)\b", re.I)
REVERSAL_WORDS = re.compile(r"\b(refund(?:ed)?|revers(?:al|ed)|chargeback)\b", re.I)
CARD_LAST4 = re.compile(
    r"card\s*(?:no\.?|number)?\s*(?:ending|ending with|ending in|end(?:s|ing)? with)?\s*(?:no\.?)?\s*[:\-]?\s*[*xX\s]*(\d{4})\b", re.I
)
ACCT_LAST4 = re.compile(r"(?:a/c|ac|acct|account)\s*(?:no\.?|number)?\s*(?:ending(?: with| in)?)?\s*[:\-]?\s*[*xX]+\s*(\d{3,4})\b", re.I)
ACCT_LAST4_LOOSE = re.compile(r"(?:a/c|acct|account)\s*(?:no\.?|number)?\s*[:\-]?\s*[*xX]*(\d{4})\b", re.I)
VPA = re.compile(r"\b([\w.\-]{2,}@[A-Za-z][A-Za-z0-9]{1,30})\b(?!\.[A-Za-z])")
UPI_REF = re.compile(
    r"(?:UPI\s*(?:Ref(?:erence)?|txn|transaction)?\s*(?:No\.?|ID|number)?|RRN|Ref(?:erence)?\s*(?:No\.?|number|ID))\s*(?:is)?\s*[:\-]?\s*(\d{9,14})",
    re.I,
)
MERCHANT = re.compile(
    r"(?:\b(?:at|to|towards|for payment to|paid to)\s+|\b(?:Info|merchant)\s*[:\-]\s*)(?!VPA\b)([A-Za-z0-9][\w&.\-*'/ ]{1,48}?)(?=\s+(?:on|via|ref|using|for|at|with|from|dated|avl|is|was|has)\b|[.,;\n]|$)",
    re.I,
)
DATE = re.compile(
    r"\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}[- ]?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[- ,]*\d{2,4}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2},? \d{4})\b",
    re.I,
)
TIME = re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)\b", re.I)

_NOT_MERCHANT = {"your", "you", "the", "a", "an", "vpa", "account", "a/c", "card", "rs", "inr", "upi", "bank", "self"}


def _instrument(text: str, sender: SenderInfo | None, has_vpa: bool) -> str:
    low = text.lower()
    if "credit card" in low:
        return "CREDIT_CARD"
    if "debit card" in low or "atm" in low:
        return "DEBIT_CARD"
    if "upi" in low or has_vpa:
        return "UPI"
    if re.search(r"\b(neft|imps|rtgs|net ?banking|internet banking)\b", low):
        return "NETBANKING"
    if "wallet" in low or (sender and sender.kind == "wallet"):
        return "WALLET"
    if sender and sender.kind == "card":
        return "CREDIT_CARD"
    if sender and sender.kind == "upi_app":
        return "UPI"
    if re.search(r"\bcard\b", low):
        return "DEBIT_CARD"
    return "OTHER"


def _pick_amount(text: str) -> tuple[re.Match | None, re.Match | None]:
    """Return (txn amount match, balance amount match)."""
    txn, bal = None, None
    for m in AMOUNT.finditer(text):
        before = text[max(0, m.start() - 30) : m.start()]
        if BALANCE_CTX.search(before):
            bal = bal or m
            continue
        txn = txn or m
    return txn, bal


def extract_generic(email: NormalizedEmail, sender: SenderInfo | None, tz: str, dayfirst: bool) -> ParsedTxn | None:
    text = email.body_text
    flat = re.sub(r"\s+", " ", text)
    amt_m, bal_m = _pick_amount(flat)
    if not amt_m:
        return None
    amount = parse_amount(amt_m.group(1))
    if amount is None:
        return None

    # direction: keyword closest to the amount
    window = flat[max(0, amt_m.start() - 150) : amt_m.end() + 150]
    pos = amt_m.start() - max(0, amt_m.start() - 150)
    d_hits = [abs(m.start() - pos) for m in DEBIT_WORDS.finditer(window)]
    c_hits = [abs(m.start() - pos) for m in CREDIT_WORDS.finditer(window)]
    if not d_hits and not c_hits:
        d_hits = [m.start() for m in DEBIT_WORDS.finditer(flat)]
        c_hits = [m.start() for m in CREDIT_WORDS.finditer(flat)]
    if not d_hits and not c_hits:
        return None
    direction = "debit" if (min(d_hits) if d_hits else 10**9) <= (min(c_hits) if c_hits else 10**9) else "credit"

    vpa_m = VPA.search(flat)
    vpa = vpa_m.group(1) if vpa_m and "." not in vpa_m.group(1).split("@")[1] else None
    card = CARD_LAST4.search(flat)
    acct = ACCT_LAST4.search(flat) or ACCT_LAST4_LOOSE.search(flat)
    ref = UPI_REF.search(flat)
    instrument = _instrument(flat, sender, bool(vpa))

    merchant = None
    for m in MERCHANT.finditer(window):
        cand = m.group(1).strip(" .,-")
        if cand.lower() in _NOT_MERCHANT or VPA.fullmatch(cand) or re.fullmatch(r"[\d\s:/-]+", cand):
            continue
        merchant = cand
        break
    if merchant is None and vpa:
        merchant = None  # normalize_merchant derives one from the VPA later

    date_m = DATE.search(window) or DATE.search(flat)
    time_m = TIME.search(window)

    conf = 0.4 + 0.2  # amount + direction
    conf += 0.15 if instrument != "OTHER" else 0
    conf += 0.15 if (card or acct or vpa) else 0
    conf += 0.1 if (merchant or vpa) else 0

    return ParsedTxn(
        amount=amount,
        direction=direction,
        txn_datetime=parse_txn_datetime(
            date_m.group(1) if date_m else None, time_m.group(1) if time_m else None, email.received_at, tz, dayfirst
        ),
        instrument_type=instrument,
        bank_name=sender.bank if sender else None,
        account_last4=acct.group(1) if acct else None,
        card_last4=card.group(1) if card else None,
        card_network=detect_network(flat) if instrument in ("CREDIT_CARD", "DEBIT_CARD") else None,
        upi_vpa=vpa,
        upi_app=sender.bank if sender and sender.kind == "upi_app" else None,
        reference_no=ref.group(1) if ref else None,
        merchant_raw=merchant,
        balance_after=parse_amount(bal_m.group(1)) if bal_m else None,
        description=describe(text, amt_m.group(1)),
        is_reversal=bool(REVERSAL_WORDS.search(window)) and direction == "credit",
        parser_name="generic",
        confidence=round(min(conf, 0.9), 2),
    )
