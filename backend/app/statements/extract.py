"""RawRows -> Entries: dates, amounts, debit/credit, balances; then balance-continuity checks."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.statements.narration import analyze
from app.statements.spec import FormatSpec, norm
from app.statements.types import Entry, RawRow

_CENT = Decimal("0.01")
_ACCOUNT_CREDIT_WORDS = re.compile(
    r"\b(by|cr|credit|credited|deposit|refund|reversal|interest|salary|received|cashback)\b", re.I)


@dataclass
class Money:
    value: Decimal  # always positive
    negative: bool
    indicator: str | None  # cr | dr


def parse_money(v: Any) -> Money | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            d = Decimal(str(v)).quantize(_CENT)
        except InvalidOperation:
            return None
        return Money(abs(d), d < 0, None) if d != 0 else None
    s = re.sub(r"\s+", " ", str(v)).strip()
    if not s:
        return None
    indicator = None
    m = re.search(r"(?<![A-Za-z])(cr|dr)\.?\s*$", s, re.I)
    if m:
        indicator = m.group(1).lower()
        s = s[: m.start()].strip()
    s = re.sub(r"(?i)^(₹|rs\.?|inr)\s*", "", s)
    if re.search(r"[A-Za-z]", s):
        return None
    negative = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    digits = re.sub(r"[^\d.]", "", s)
    if not re.search(r"\d", digits):
        return None
    if digits.count(".") > 1:
        head, _, tail = digits.rpartition(".")
        digits = head.replace(".", "") + "." + tail
    try:
        d = Decimal(digits).quantize(_CENT)
    except InvalidOperation:
        return None
    return Money(d, negative, indicator) if d != 0 else None


def _indicator(v: Any) -> str | None:
    n = norm(v)
    if n in ("cr", "c", "credit", "deposit", "cr cr"):
        return "cr"
    if n in ("dr", "d", "debit", "withdrawal", "dr dr"):
        return "dr"
    return None


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def to_entries(rows: list[RawRow], spec: FormatSpec, kind: str) -> tuple[list[Entry], int]:
    """Returns (entries, rows_dropped)."""
    entries: list[Entry] = []
    dropped = 0
    for r in rows:
        c = r.cells
        d = spec.parse_date(c.get("date")) or spec.parse_date(c.get("value_date"))
        if d is None:
            dropped += 1
            continue
        value_date = spec.parse_date(c.get("value_date")) if c.get("date") else None
        desc = _clean(c.get("description"))
        if any(p.search(desc) for p in spec.skip_row_patterns):
            continue
        debit, credit = parse_money(c.get("debit")), parse_money(c.get("credit"))
        issues: list[str] = []
        direction: str | None
        if debit and not credit:
            amount, direction, source = debit.value, "debit", "column"
        elif credit and not debit:
            amount, direction, source = credit.value, "credit", "column"
        elif debit and credit:
            amount, direction, source = debit.value, "debit", "column"
            issues.append("Row has both a withdrawal and a deposit - imported as the withdrawal")
        else:
            amt = parse_money(c.get("amount"))
            if amt is None:
                dropped += 1
                continue
            amount, direction, source = amt.value, None, "column"
            ind = _indicator(c.get("dr_cr")) or amt.indicator
            if ind:
                direction, source = ("credit" if ind == "cr" else "debit"), "indicator"
            elif amt.negative:
                # bank exports show withdrawals negative; card exports show payments/refunds negative
                direction, source = ("credit" if kind == "credit_card" else "debit"), "sign"
        bal = parse_money(c.get("balance"))
        balance = None
        if bal is not None:
            balance = -bal.value if (bal.negative or bal.indicator == "dr") else bal.value
        elif _clean(c.get("balance")) in ("0", "0.00"):
            balance = Decimal("0.00")
        ref_cell = _clean(c.get("reference"))
        if ref_cell and (re.fullmatch(r"0+", ref_cell) or len(ref_cell) > 64):
            ref_cell = ""
        nar = analyze(desc, kind, spec)
        entries.append(Entry(
            txn_date=d, value_date=value_date, description=desc[:2000], amount=amount, direction=direction,
            balance=balance, reference_no=(nar.reference or ref_cell or None), page=r.page, issues=issues,
            direction_source=source, instrument_type=nar.instrument_type, merchant_raw=nar.merchant,
            upi_vpa=nar.vpa, card_last4=nar.card_last4,
        ))
    return entries, dropped


def reconcile(entries: list[Entry], kind: str, spec: FormatSpec) -> tuple[int, int]:
    """Check running balances (and use them to decide debit/credit where the file doesn't say).

    Returns (rows checked, rows that add up)."""
    if not entries:
        return 0, 0
    chron = entries if entries[0].txn_date <= entries[-1].txn_date else list(reversed(entries))
    checked = ok = 0
    prev: Entry | None = None
    for e in chron:
        if prev is not None and prev.balance is not None and e.balance is not None:
            delta = e.balance - prev.balance
            if e.direction is None:
                if delta == e.amount:
                    e.direction, e.direction_source = "credit", "balance"
                elif delta == -e.amount:
                    e.direction, e.direction_source = "debit", "balance"
            if e.direction is not None:
                checked += 1
                if delta == (e.amount if e.direction == "credit" else -e.amount):
                    ok += 1
                else:
                    e.issues.append("Running balance doesn't add up at this row - check the amount")
        prev = e
    for e in entries:
        if e.direction is not None:
            continue
        low = e.description.lower()
        if kind == "credit_card":
            credit = any(w in low for w in spec.card_credit_words)
            e.direction, e.direction_source = ("credit" if credit else "debit"), "words"
        else:
            credit = bool(_ACCOUNT_CREDIT_WORDS.search(low))
            e.direction, e.direction_source = ("credit" if credit else "debit"), "default"
            e.issues.append("Debit/credit was guessed - please check")
    return checked, ok
