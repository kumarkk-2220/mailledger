"""Statement-level facts from the header text: bank, card vs account, last 4 digits, period, holder name."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.statements.spec import FormatSpec

_DATE = r"(\d{1,2}[\s/\-.][A-Za-z]{3,9}[\s/\-.,]*\d{2,4}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2})"
PERIOD_RX = re.compile(
    rf"(?:period|from|statement\s+date\s+from|for\s+the\s+period)\s*(?:of)?\s*[:\-]?\s*{_DATE}\s*(?:to|till|-|–)\s*:?\s*{_DATE}",
    re.I)
CARD_NO_RX = re.compile(r"card\s*(?:no|number|num)?\.?\s*[:\-]?\s*([0-9Xx*][0-9Xx* \-]{7,24}\d{4})\b", re.I)
ACCT_NO_RX = re.compile(r"(?:a/?c|account)\s*(?:no|number|num)?\.?\s*[:\-]?\s*([0-9Xx*][0-9Xx*\-]{3,24})", re.I)
HOLDER_RXS = [
    re.compile(r"(?im)^\s*(?:customer\s*name|account\s*holder(?:'?s)?\s*name|name\s*of\s*(?:the\s*)?"
               r"(?:customer|account\s*holder)|card\s*holder\s*name|primary\s*card\s*holder|name)\s*[:\-]\s*"
               r"([A-Za-z][A-Za-z .']{2,80})"),
    re.compile(r"(?m)^\s*(?:MR|MRS|MS|MISS|SHRI|SMT|DR|M/S)\.?\s+([A-Z][A-Za-z .']{2,80})"),
]
_LABEL_CUT = re.compile(
    r"\s+(?:account|a/c|branch|customer|cust|address|ifsc|micr|date|statement|period|email|phone|mobile|joint|"
    r"nomination|currency|card|from|to|payment|total|minimum|due|credit|available|limit|amount|gstin|pan)\b.*$",
    re.I)
_TITLE = re.compile(r"^(?:mr|mrs|ms|miss|shri|smt|dr|m/s)\.?\s+", re.I)


@dataclass
class StatementMeta:
    kind: str
    bank_name: str | None
    last4: str | None
    holder_name: str | None
    period_start: date | None
    period_end: date | None


def detect(text: str, spec: FormatSpec) -> StatementMeta:
    lines = text.splitlines()
    head = "\n".join(lines[:40])
    low = text.lower()
    hits = sum(1 for p in spec.card_patterns if p in low)
    kind = "credit_card" if hits >= spec.card_min_hits else "account"
    return StatementMeta(kind, _bank(head, text, spec), _last4(head, text, kind), _holder(head),
                         *_period(text, spec))


def _bank(head: str, text: str, spec: FormatSpec) -> str | None:
    best: tuple[int, int, str] | None = None
    for idx, (name, pats) in enumerate(spec.banks):
        for p in pats:
            m = p.search(head)
            if m and (best is None or (m.start(), idx) < best[:2]):
                best = (m.start(), idx, name)
    if best:
        return best[2]
    counts = [(sum(len(p.findall(text)) for p in pats), name) for name, pats in spec.banks]
    n, name = max(counts, default=(0, None))
    return name if n else None


def _last4(head: str, text: str, kind: str) -> str | None:
    rx = CARD_NO_RX if kind == "credit_card" else ACCT_NO_RX
    for hay in (head, text[:20000]):
        for m in rx.finditer(hay):
            digits = re.sub(r"\D", "", m.group(1))
            if len(digits) >= 4 and m.group(1).strip()[-1].isdigit():
                return digits[-4:]
    return None


def _holder(head: str) -> str | None:
    for rx in HOLDER_RXS:
        m = rx.search(head)
        if m:
            name = _LABEL_CUT.sub("", m.group(1)).strip(" .,'")
            name = _TITLE.sub("", name).strip()
            if len(name) >= 3 and len(name.split()) <= 6:
                return name[:200]
    return None


def _period(text: str, spec: FormatSpec) -> tuple[date | None, date | None]:
    m = PERIOD_RX.search(text[:20000])
    if not m:
        return None, None
    a, b = spec.parse_date(m.group(1)), spec.parse_date(m.group(2))
    if a and b and a <= b:
        return a, b
    return None, None
