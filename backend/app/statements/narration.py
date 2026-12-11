"""Understand a statement narration: payment type, counterparty, UPI VPA / reference, debit-card last 4.

    'UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099-412345678901-PAYMENT'        -> UPI, SWIGGY, swiggy@icici, 412345678901
    'TO TRANSFER-UPI/DR/412345678901/RAHUL SHARMA/SBIN/rahul@oksbi/'   -> UPI, RAHUL SHARMA
    'POS 416021XXXXXX1234 AMAZON PAY INDIA'                           -> DEBIT_CARD, AMAZON PAY INDIA, card 1234
    'NEFT DR-HDFC0001234-ACME CORP-NETBANK, MUM-N123456789-INV 42'     -> NETBANKING, ACME CORP
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.statements.spec import FormatSpec, norm

VPA_RX = re.compile(r"(?<![A-Za-z0-9._])[A-Za-z0-9][A-Za-z0-9._]{1,}@[A-Za-z][A-Za-z0-9]{1,}\b")
RRN_RX = re.compile(r"(?<!\d)\d{12}(?!\d)")
CARD_RX = re.compile(r"\b\d{0,6}[Xx*]{4,}(\d{4})\b")
IFSC_RX = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


@dataclass
class Narration:
    instrument_type: str
    merchant: str | None
    vpa: str | None
    reference: str | None
    card_last4: str | None


def analyze(text: str, kind: str, spec: FormatSpec) -> Narration:
    desc = re.sub(r"\s+", " ", text or "").strip()
    vpa_m = VPA_RX.search(desc)
    vpa = vpa_m.group(0).lower() if vpa_m else None
    card_m = CARD_RX.search(desc)
    card_last4 = card_m.group(1) if card_m else None

    if kind == "credit_card":
        itype = "CREDIT_CARD"
    else:
        itype = next((t for rx, t in spec.instrument_rules if rx.search(desc)), "OTHER")
    ref = None
    if itype == "UPI" or "UPI" in desc.upper():
        m = RRN_RX.search(desc)
        ref = m.group(0) if m else None

    merchant = next((name for rx, name in spec.merchant_rules if rx.search(desc)), None)
    if merchant is None:
        merchant = desc if kind == "credit_card" else _counterparty(desc, spec)
    return Narration(itype, merchant, vpa, ref, card_last4)


def _counterparty(desc: str, spec: FormatSpec) -> str | None:
    cleaned = CARD_RX.sub(" ", desc)
    for tok in re.split(r"[-/|:]+|\s{2,}", cleaned):
        tok = tok.strip(" .,*#")
        n = norm(tok)
        if not n or n in spec.stop_tokens or "@" in tok:
            continue
        if any(n.startswith(p) for p in spec.note_prefixes):
            continue
        # drop leading type words inside a token: "POS AMAZON PAY" -> "AMAZON PAY"
        words = tok.split()
        while words and norm(words[0]) in spec.stop_tokens:
            words.pop(0)
        tok = " ".join(words)
        if not tok:
            continue
        up = tok.upper()
        if IFSC_RX.match(up) or up in spec.bank_codes or "BANK" in up.split():
            continue
        letters = sum(ch.isalpha() for ch in tok)
        digits = sum(ch.isdigit() for ch in tok)
        if letters < 3 or digits > 0.3 * max(1, len(tok.replace(" ", ""))):
            continue
        return tok[:120]
    return None
