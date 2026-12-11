from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any


class StatementError(Exception):
    """User-facing failure. `code` lets the UI react (e.g. ask for the password)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    words: list[Word]
    page: int

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Document:
    file_type: str  # pdf | csv | xlsx | xls | html
    text: str  # plain text used for bank / account / period detection
    page_count: int = 1
    was_encrypted: bool = False
    pages: list[list[Line]] = field(default_factory=list)  # PDF words grouped into lines
    tables: list[tuple[int, list[list[Any]]]] = field(default_factory=list)  # PDF ruled tables (page, rows)
    grid: list[list[Any]] = field(default_factory=list)  # CSV / Excel rows


@dataclass
class RawRow:
    """One transaction-shaped row: field name -> cell text/value, before interpretation."""

    cells: dict[str, Any]
    page: int | None = None


@dataclass
class Entry:
    txn_date: date
    description: str
    amount: Decimal
    direction: str | None  # None until resolved (balance delta / statement default)
    balance: Decimal | None = None
    value_date: date | None = None
    reference_no: str | None = None
    page: int | None = None
    issues: list[str] = field(default_factory=list)
    direction_source: str = "column"  # column | indicator | sign | balance | words | default
    # from the narration
    instrument_type: str = "OTHER"
    merchant_raw: str | None = None
    upi_vpa: str | None = None
    card_last4: str | None = None


@dataclass
class ParsedStatement:
    entries: list[Entry]
    engine: str
    kind: str  # account | credit_card
    bank_name: str | None
    last4: str | None
    holder_name: str | None
    period_start: date | None
    period_end: date | None
    balance_checked: int
    balance_ok: int
    warnings: list[str]
