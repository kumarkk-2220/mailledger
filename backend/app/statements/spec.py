"""Loads config/statements.yaml into a ready-to-use matcher (header synonyms, date formats, narration rules)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

NUMERIC_FIELDS = ("debit", "credit", "amount", "balance")


def norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


@dataclass
class FormatSpec:
    synonyms: list[tuple[tuple[str, ...], str]]  # longest first
    min_header_fields: int
    date_formats: list[str]
    stop_patterns: list[re.Pattern]
    skip_row_patterns: list[re.Pattern]
    card_min_hits: int
    card_patterns: list[str]
    card_credit_words: list[str]
    banks: list[tuple[str, list[re.Pattern]]]
    instrument_rules: list[tuple[re.Pattern, str]]
    merchant_rules: list[tuple[re.Pattern, str]]
    stop_tokens: set[str]
    note_prefixes: tuple[str, ...]
    bank_codes: set[str]
    raw: dict = field(default_factory=dict)

    # ----------------------------------------------------------- headers
    def match_cell(self, text: Any) -> str | None:
        """Field for one header cell ('Withdrawal Amount (INR)' -> debit), or None."""
        toks = norm(text).split()
        if not toks or len(toks) > 8:
            return None
        for syn, fld in self.synonyms:
            n = len(syn)
            if any(tuple(toks[i:i + n]) == syn for i in range(len(toks) - n + 1)):
                return fld
        return None

    def match_tokens(self, toks: list[str], ok=None) -> list[tuple[int, int, str]]:
        """Greedy longest-first phrase matching over a token stream -> (start, end_exclusive, field).

        `ok(start, end)` can veto a phrase (e.g. its words are in two different columns), so a shorter one is tried.
        """
        out: list[tuple[int, int, str]] = []
        i = 0
        while i < len(toks):
            for syn, fld in self.synonyms:
                n = len(syn)
                if tuple(toks[i:i + n]) == syn and (ok is None or ok(i, i + n)):
                    out.append((i, i + n, fld))
                    i += n
                    break
            else:
                i += 1
        return out

    def is_header(self, fields: list[str]) -> bool:
        fs = set(fields) - {"ignore"}
        has_date = bool(fs & {"date", "value_date"})
        has_amount = bool(fs & {"debit", "credit", "amount"})
        return has_date and has_amount and len(fs) >= self.min_header_fields

    # ----------------------------------------------------------- values
    def parse_date(self, value: Any, strict: bool = False) -> date | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        s = re.sub(r"\s+", " ", str(value)).strip().strip(",")
        if not s or len(s) > 40 or not re.search(r"\d", s):
            return None
        candidates = [s]
        if not strict:
            parts = s.split(" ")
            candidates += [" ".join(parts[:k]) for k in (3, 2, 1) if len(parts) > k]  # "01 Apr 2024 10:22" etc.
        for c in candidates:
            for fmt in self.date_formats:
                try:
                    d = datetime.strptime(c, fmt).date()
                except ValueError:
                    continue
                if 2000 <= d.year <= datetime.now().year + 1:
                    return d
        return None


def _rx(items: list[str]) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in items or []]


@lru_cache(maxsize=8)
def _load(path: str, mtime: float) -> FormatSpec:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    syn = sorted(
        {(tuple(norm(s).split()), fld) for fld, items in (data.get("columns") or {}).items() for s in items if norm(s)},
        key=lambda x: (-len(x[0]), -len(" ".join(x[0]))),
    )
    card = data.get("card_statement") or {}
    nar = data.get("narration") or {}
    return FormatSpec(
        synonyms=syn,
        min_header_fields=int(data.get("min_header_fields", 3)),
        date_formats=list(data.get("date_formats") or ["%d/%m/%Y"]),
        stop_patterns=_rx(data.get("stop_patterns")),
        skip_row_patterns=_rx(data.get("skip_row_patterns")),
        card_min_hits=int(card.get("min_hits", 2)),
        card_patterns=[p.lower() for p in card.get("patterns", [])],
        card_credit_words=[p.lower() for p in card.get("credit_words", [])],
        banks=[(b["name"], _rx(b.get("patterns", []))) for b in data.get("banks", [])],
        instrument_rules=[(re.compile(r["pattern"], re.I), r["type"]) for r in nar.get("instrument_rules", [])],
        merchant_rules=[(re.compile(r["pattern"], re.I), r["merchant"]) for r in nar.get("merchant_rules", [])],
        stop_tokens={norm(t) for t in nar.get("stop_tokens", [])},
        note_prefixes=tuple(norm(t) for t in nar.get("note_prefixes", [])),
        bank_codes={c.upper() for c in nar.get("bank_codes", [])},
        raw=data,
    )


def load_spec(path: Path) -> FormatSpec:
    return _load(str(path), path.stat().st_mtime)
