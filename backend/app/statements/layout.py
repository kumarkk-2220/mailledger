"""Turn a Document into transaction-shaped rows (field -> cell text).

Three engines, all driven by config/statements.yaml:
  * sheet  - CSV / Excel / HTML rows and PDF ruled tables: find the header row, map columns by synonym.
  * layout - PDF text without ruling lines: find the header line, derive column positions from the header words,
             then place every word of the following lines into a column (numbers by right alignment, text by
             left alignment). Wrapped narrations are joined onto their row.
  * lines  - last resort for PDFs without a recognisable header: "<date> <description> <amount> [Cr] [balance]".
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.statements.spec import NUMERIC_FIELDS, FormatSpec, norm
from app.statements.types import Line, RawRow, Word

AMOUNT_RX = re.compile(r"^[-+]?\(?(?:₹|rs\.?|inr)?\s*-?[\d,]*\d\.\d{1,2}\)?-?(?:\s*(?:cr|dr)\.?)?$", re.I)
_CRDR = {"cr", "dr", "cr.", "dr."}


def _txt(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip()


# ------------------------------------------------------------------ sheet engine
class GridReader:
    """Rows of cells -> RawRows. Keeps the column mapping across tables (PDF tables continue on the next page)."""

    def __init__(self, spec: FormatSpec):
        self.spec = spec
        self.mapping: dict[int, str] | None = None
        self.width = 0
        self.rows: list[RawRow] = []

    def feed(self, grid: list[list[Any]], page: int | None = None) -> None:
        for row in grid:
            cells = list(row or [])
            if not any(_txt(c) for c in cells):
                continue
            fields = [self.spec.match_cell(c) if isinstance(c, str) else None for c in cells]
            if self.spec.is_header([f for f in fields if f]):
                self.mapping, self.width = {}, len(cells)
                for idx, f in enumerate(fields):
                    if f and f not in self.mapping.values():
                        self.mapping[idx] = f
                continue
            if self.mapping is None:
                continue
            rec = {f: cells[i] if i < len(cells) else None for i, f in self.mapping.items() if f != "ignore"}
            date_ok = self.spec.parse_date(rec.get("date")) or self.spec.parse_date(rec.get("value_date"))
            if not date_ok:
                # a wrapped narration (or a row split across pages): text only, no amounts
                if self.rows and not any(_txt(rec.get(f)) for f in NUMERIC_FIELDS):
                    extra = _txt(rec.get("description"))
                    if extra:
                        prev = self.rows[-1].cells
                        prev["description"] = f"{_txt(prev.get('description'))} {extra}".strip()
                continue
            self.rows.append(RawRow(rec, page))


def rows_from_grid(grid: list[list[Any]], spec: FormatSpec) -> list[RawRow]:
    g = GridReader(spec)
    g.feed(grid)
    return g.rows


def rows_from_tables(tables: list[tuple[int, list[list[Any]]]], spec: FormatSpec) -> list[RawRow]:
    g = GridReader(spec)
    for page, table in tables:
        if g.mapping is not None and table and len(table[0]) != g.width:
            g.mapping = None if not any(spec.match_cell(c) for c in table[0] if isinstance(c, str)) else g.mapping
        g.feed(table, page)
    return g.rows


# ------------------------------------------------------------------ layout engine
@dataclass
class Column:
    field: str
    x0: float
    x1: float

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


def _columns_from_words(words: list[Word], spec: FormatSpec) -> list[Column]:
    toks: list[str] = []
    owner: list[int] = []
    for wi, w in enumerate(words):
        for t in norm(w.text).split():
            toks.append(t)
            owner.append(wi)

    def same_column(s: int, e: int) -> bool:  # a header phrase must not jump across a column gap
        idx = sorted(set(owner[s:e]))
        ws = [words[k] for k in idx]
        return all(b.x0 - a.x1 <= max(4.0, 0.9 * (a.bottom - a.top)) for a, b in zip(ws, ws[1:]))

    cols: list[Column] = []
    seen: set[str] = set()
    for s, e, fld in spec.match_tokens(toks, ok=same_column):
        ws = [words[k] for k in sorted(set(owner[s:e]))]
        if fld in seen and fld != "ignore":
            continue
        seen.add(fld)
        cols.append(Column(fld, min(w.x0 for w in ws), max(w.x1 for w in ws)))
    return sorted(cols, key=lambda c: c.x0)


def _stack(a: Line, b: Line) -> list[Word]:
    """Merge a two-line header: words of line b sitting under a word of line a join it ('Value' + 'Date')."""
    merged = [Word(w.text, w.x0, w.x1, w.top, w.bottom) for w in a.words]
    for w in b.words:
        hit = next((m for m in merged if min(m.x1, w.x1) - max(m.x0, w.x0) > 0), None)
        if hit:
            hit.text, hit.x0, hit.x1 = f"{hit.text} {w.text}", min(hit.x0, w.x0), max(hit.x1, w.x1)
        else:
            merged.append(Word(w.text, w.x0, w.x1, w.top, w.bottom))
    return sorted(merged, key=lambda w: w.x0)


def detect_header(lines: list[Line], i: int, spec: FormatSpec) -> tuple[list[Column], int] | None:
    one = _columns_from_words(lines[i].words, spec)
    best, used = one, 1
    if i + 1 < len(lines):
        a, b = lines[i], lines[i + 1]
        looks_like_data = any(AMOUNT_RX.match(w.text) or spec.parse_date(w.text) for w in b.words)
        if not looks_like_data and b.top - a.bottom < 1.2 * a.height:
            two = _columns_from_words(_stack(a, b), spec)
            if len({c.field for c in two}) > len({c.field for c in one}):
                best, used = two, 2
    if spec.is_header([c.field for c in best]):
        return best, used
    return None


def _merge_suffixes(words: list[Word]) -> list[Word]:
    """'1,234.00' 'Cr' -> '1,234.00 Cr' (only when there is no separate Dr/Cr column)."""
    out: list[Word] = []
    for w in words:
        if out and w.text.lower() in _CRDR and AMOUNT_RX.match(out[-1].text) and w.x0 - out[-1].x1 < 12:
            p = out[-1]
            out[-1] = Word(f"{p.text} {w.text}", p.x0, w.x1, p.top, p.bottom)
        else:
            out.append(w)
    return out


def assign(words: list[Word], columns: list[Column]) -> dict[str, str]:
    cols = sorted(columns, key=lambda c: c.x0)
    if not any(c.field == "dr_cr" for c in cols):
        words = _merge_suffixes(words)
    nums = [c for c in cols if c.field in NUMERIC_FIELDS]
    first_num_x0 = min((c.x0 for c in nums), default=float("inf"))
    buckets: dict[str, list[str]] = defaultdict(list)
    for w in words:
        if nums and AMOUNT_RX.match(w.text) and w.x1 >= first_num_x0 - 40:
            # numbers: right/centre/left aligned under their header - nearest by any of the three
            col = min(nums, key=lambda c: min(abs(w.x1 - c.x1), abs(w.center - c.center), abs(w.x0 - c.x0)))
        else:
            # text is left aligned: the right-most column that starts at or before the word
            starts = [c for c in cols if c.x0 - 6 <= w.x0]
            col = starts[-1] if starts else cols[0]
        buckets[col.field].append(w.text)
    return {f: " ".join(ts) for f, ts in buckets.items() if f != "ignore"}


def rows_from_layout(pages: list[list[Line]], spec: FormatSpec) -> list[RawRow]:
    columns: list[Column] | None = None
    out: list[RawRow] = []
    for lines in pages:
        current: RawRow | None = None  # never glue page-top text onto the previous page's last row
        active = columns is not None
        last_bottom = 0.0
        i = 0
        while i < len(lines):
            hdr = detect_header(lines, i, spec)
            if hdr:
                columns, used = hdr
                active, current = True, None
                i += used
                continue
            line = lines[i]
            i += 1
            if not active or columns is None:
                continue
            if any(p.search(line.text) for p in spec.stop_patterns):
                active, current = False, None
                continue
            cells = assign(line.words, columns)
            fields = {c.field for c in columns}
            date_cell = cells.get("date") if "date" in fields else cells.get("value_date")
            has_amount = any(cells.get(f) for f in ("debit", "credit", "amount"))
            if spec.parse_date(date_cell):
                current = RawRow(cells, line.page)
                out.append(current)
                last_bottom = line.bottom
                continue
            if current is None:
                continue
            if line.top - last_bottom > 2.5 * line.height:  # far below: not part of this row
                current = None
                continue
            row_has_amount = any(current.cells.get(f) for f in ("debit", "credit", "amount"))
            if has_amount and row_has_amount:  # a second set of amounts = some other block, not a wrap
                current = None
                continue
            for f, v in cells.items():
                if f in ("description", "reference") or (f in NUMERIC_FIELDS and not current.cells.get(f)):
                    current.cells[f] = f"{current.cells.get(f, '')} {v}".strip()
            last_bottom = line.bottom
    return out


# ------------------------------------------------------------------ line engine (no header)
def rows_from_lines(pages: list[list[Line]], spec: FormatSpec) -> list[RawRow]:
    out: list[RawRow] = []
    for lines in pages:
        for line in lines:
            if any(p.search(line.text) for p in spec.stop_patterns):
                continue
            words = _merge_suffixes(line.words)
            texts = [w.text for w in words]
            date_len = next((k for k in (3, 2, 1) if len(texts) > k and spec.parse_date(" ".join(texts[:k]), strict=True)), 0)
            if not date_len:
                continue
            tail: list[str] = []
            j = len(texts)
            while j > date_len and len(tail) < 2 and AMOUNT_RX.match(texts[j - 1]):
                tail.insert(0, texts[j - 1])
                j -= 1
            # skip a value date right after the txn date ("01/04/24 01/04/24 ...")
            k = date_len
            if k < j and spec.parse_date(texts[k], strict=True):
                k += 1
            desc = " ".join(texts[k:j])
            if not tail or not re.search(r"[A-Za-z]{2}", desc):
                continue
            cells = {"date": " ".join(texts[:date_len]), "description": desc, "amount": tail[0]}
            if len(tail) == 2:
                cells["balance"] = tail[1]
            out.append(RawRow(cells, line.page))
    return out
