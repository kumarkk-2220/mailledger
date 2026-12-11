"""Open an uploaded statement (PDF / CSV / XLS / XLSX, optionally password-protected) into a `Document`.

Libraries (all open source): pdfplumber + pdfminer.six (MIT) for PDFs incl. RC4/AES encryption, openpyxl (MIT)
for .xlsx, xlrd (BSD) for legacy .xls, msoffcrypto-tool (MIT) for password-protected Excel files.
The password is only used in memory to open the file; it is never stored or logged.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import PurePath
from typing import Any

from app.statements.types import Document, Line, StatementError, Word

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def sniff_type(file_name: str, data: bytes) -> str:
    head = data[:2048].lstrip()
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    if data[:8] == OLE_MAGIC:
        return "ole"  # legacy .xls OR a password-protected .xlsx (both are OLE containers)
    if head[:1] == b"<" and b"<table" in data[:200_000].lower():
        return "html"  # several banks' ".xls" downloads are really HTML tables
    ext = PurePath(file_name or "").suffix.lower()
    if ext in (".csv", ".txt", ".tsv", ".xls"):
        return "csv"
    raise StatementError("unsupported", "Unsupported file. Upload a PDF, CSV, XLS or XLSX statement.")


def read_document(data: bytes, file_name: str, password: str | None, max_pages: int) -> Document:
    kind = sniff_type(file_name, data)
    if kind == "pdf":
        return _read_pdf(data, password, max_pages)
    if kind == "ole":
        return _read_ole(data, password)
    if kind == "xlsx":
        return _read_xlsx(data, encrypted=False)
    if kind == "html":
        return _read_html(data)
    return _read_csv(data)


# ------------------------------------------------------------------ PDF
def _is_password_error(exc: BaseException) -> bool:
    from pdfminer.pdfdocument import PDFPasswordIncorrect  # noqa: PLC0415

    seen: list[BaseException | object] = [exc, *getattr(exc, "args", ())]
    return any(isinstance(e, PDFPasswordIncorrect) for e in seen) or "PasswordIncorrect" in repr(exc)


def _read_pdf(data: bytes, password: str | None, max_pages: int) -> Document:
    import pdfplumber  # noqa: PLC0415

    encrypted = b"/Encrypt" in data
    try:
        pdf = pdfplumber.open(io.BytesIO(data), password=password or "")
    except Exception as e:  # noqa: BLE001 - pdfminer raises many types for broken files
        if _is_password_error(e):
            if password:
                raise StatementError("wrong_password", "That password didn't open the file. Check it and try again.") from None
            raise StatementError("password_required", "This statement is password-protected. Enter its password.") from None
        raise StatementError("corrupt", "Could not open this PDF - is the file complete?") from None

    with pdf:
        if len(pdf.pages) > max_pages:
            raise StatementError("too_many_pages", f"This PDF has {len(pdf.pages)} pages; the limit is {max_pages}.")
        pages: list[list[Line]] = []
        tables: list[tuple[int, list[list[Any]]]] = []
        texts: list[str] = []
        for no, page in enumerate(pdf.pages, 1):
            words = [Word(w["text"], float(w["x0"]), float(w["x1"]), float(w["top"]), float(w["bottom"]))
                     for w in page.extract_words(keep_blank_chars=False, use_text_flow=False)]
            lines = group_lines(words, no)
            pages.append(lines)
            texts.append("\n".join(ln.text for ln in lines))
            try:
                for t in page.extract_tables():  # ruled (bordered) tables
                    if t and len(t) > 1:
                        tables.append((no, t))
            except Exception:  # noqa: BLE001 - table finder is best effort
                pass
    text = "\n".join(texts)
    if len(text.strip()) < 20:
        raise StatementError(
            "no_text",
            "This PDF has no readable text (it looks scanned). Download the statement again from net banking "
            "as a text PDF, CSV or Excel file.")
    return Document("pdf", text, page_count=len(pages), was_encrypted=encrypted, pages=pages, tables=tables)


def group_lines(words: list[Word], page: int) -> list[Line]:
    """Cluster words into visual lines by vertical position, left-to-right within a line."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (round(w.top, 1), w.x0)):
        if lines:
            cur = lines[-1]
            ref_top = sum(x.top for x in cur) / len(cur)
            height = max(1.0, cur[0].bottom - cur[0].top)
            if abs(w.top - ref_top) <= max(2.0, 0.45 * height):
                cur.append(w)
                continue
        lines.append([w])
    return [Line(sorted(ws, key=lambda w: w.x0), page) for ws in lines]


# ------------------------------------------------------------------ Excel / CSV / HTML
def _read_ole(data: bytes, password: str | None) -> Document:
    import msoffcrypto  # noqa: PLC0415

    try:
        office = msoffcrypto.OfficeFile(io.BytesIO(data))
        encrypted = office.is_encrypted()
    except Exception:  # noqa: BLE001 - not an Office container msoffcrypto understands -> try as plain .xls
        encrypted = False
    if not encrypted:
        return _read_xls(data, encrypted=False)
    if not password:
        raise StatementError("password_required", "This statement is password-protected. Enter its password.")
    out = io.BytesIO()
    try:
        office.load_key(password=password)
        office.decrypt(out)
    except Exception:  # noqa: BLE001 - msoffcrypto raises InvalidKeyError / DecryptionError
        raise StatementError("wrong_password", "That password didn't open the file. Check it and try again.") from None
    plain = out.getvalue()
    return _read_xlsx(plain, encrypted=True) if plain[:4] == b"PK\x03\x04" else _read_xls(plain, encrypted=True)


def _read_xlsx(data: bytes, encrypted: bool) -> Document:
    import openpyxl  # noqa: PLC0415

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        raise StatementError("corrupt", "Could not open this Excel file.") from None
    grid: list[list[Any]] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            grid.append(list(row))
        grid.append([])
    wb.close()
    return _grid_doc("xlsx", grid, encrypted)


def _read_xls(data: bytes, encrypted: bool) -> Document:
    import xlrd  # noqa: PLC0415

    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception:  # noqa: BLE001
        raise StatementError("corrupt", "Could not open this XLS file.") from None
    grid: list[list[Any]] = []
    for sh in book.sheets():
        for r in range(sh.nrows):
            row: list[Any] = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:  # noqa: BLE001
                        row.append(cell.value)
                else:
                    row.append(cell.value)
            grid.append(row)
        grid.append([])
    return _grid_doc("xls", grid, encrypted)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_csv(data: bytes) -> Document:
    text = _decode(data)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = "\t" if sample.count("\t") > sample.count(",") else ","
    grid = [row for row in csv.reader(io.StringIO(text), delimiter=delim)]
    return _grid_doc("csv", grid, False)


def _read_html(data: bytes) -> Document:
    from selectolax.lexbor import LexborHTMLParser  # noqa: PLC0415

    tree = LexborHTMLParser(_decode(data))
    grid = [[c.text(separator=" ", strip=True) for c in tr.css("td, th")] for tr in tree.css("tr")]
    return _grid_doc("html", grid, False)


def _grid_doc(kind: str, grid: list[list[Any]], encrypted: bool) -> Document:
    text = "\n".join(" ".join(_cell_text(c) for c in row if c not in (None, "")) for row in grid[:80])
    if not any(any(c not in (None, "") for c in row) for row in grid):
        raise StatementError("no_rows", "The file is empty.")
    return Document(kind, text, page_count=1, was_encrypted=encrypted, grid=grid)


def _cell_text(c: Any) -> str:
    if isinstance(c, (datetime, date)):
        return c.strftime("%d/%m/%Y")
    return str(c)
