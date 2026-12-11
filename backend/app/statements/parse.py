"""Document -> ParsedStatement: runs every applicable engine and keeps the one that reads the file best."""
from __future__ import annotations

from app.statements.extract import reconcile, to_entries
from app.statements.layout import rows_from_grid, rows_from_layout, rows_from_lines, rows_from_tables
from app.statements.metadata import detect
from app.statements.spec import FormatSpec
from app.statements.types import Document, Entry, ParsedStatement


def parse_document(doc: Document, spec: FormatSpec, kind: str | None = None) -> ParsedStatement:
    meta = detect(doc.text, spec)
    kind = kind or meta.kind

    candidates = []
    if doc.grid:
        candidates.append(("sheet", rows_from_grid(doc.grid, spec)))
    else:
        if doc.tables:
            candidates.append(("table", rows_from_tables(doc.tables, spec)))
        candidates.append(("layout", rows_from_layout(doc.pages, spec)))

    best: tuple[tuple, str, list[Entry], int, int, int] | None = None
    for engine, rows in candidates:
        entries, dropped = to_entries(rows, spec, kind)
        checked, ok = reconcile(entries, kind, spec)
        score = (len(entries) + 2 * ok - dropped, ok)
        if entries and (best is None or score > best[0]):
            best = (score, engine, entries, dropped, checked, ok)
    if best is None and doc.pages:
        entries, dropped = to_entries(rows_from_lines(doc.pages, spec), spec, kind)
        checked, ok = reconcile(entries, kind, spec)
        if entries:
            best = ((0,), "lines", entries, dropped, checked, ok)
    if best is None:
        return ParsedStatement([], "none", kind, meta.bank_name, meta.last4, meta.holder_name, meta.period_start,
                               meta.period_end, 0, 0, [])

    _, engine, entries, dropped, checked, ok = best
    warnings: list[str] = []
    if engine == "lines":
        warnings.append("No column headings were recognised, so rows were read line by line - check debit/credit.")
    if dropped:
        warnings.append(f"{dropped} row(s) had a date but no readable amount and were left out.")
    if checked and ok < checked:
        warnings.append(f"Running balance adds up on {ok} of {checked} rows - rows marked with ⚠ need a look.")
    guessed = sum(1 for e in entries if e.direction_source == "default")
    if guessed:
        warnings.append(f"Debit/credit was guessed for {guessed} row(s).")
    dates = [e.txn_date for e in entries]
    return ParsedStatement(
        entries=entries, engine=engine, kind=kind, bank_name=meta.bank_name, last4=meta.last4,
        holder_name=meta.holder_name, period_start=meta.period_start or min(dates),
        period_end=meta.period_end or max(dates), balance_checked=checked, balance_ok=ok, warnings=warnings,
    )
