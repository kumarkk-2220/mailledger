"""Synthetic bank statements (PDF / CSV / XLSX) shaped like real Indian bank downloads. All data is fake."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class Row:
    date: str  # dd/mm/yy
    narration: str  # may contain "\n" for wrapped lines
    ref: str
    debit: str = ""
    credit: str = ""


def with_balances(rows: list[Row], opening: str) -> list[tuple[Row, str]]:
    bal = Decimal(opening)
    out = []
    for r in rows:
        bal = bal - Decimal(r.debit or "0") + Decimal(r.credit or "0")
        out.append((r, f"{bal:,.2f}"))
    return out


def _encrypt(data: bytes, password: str | None, aes: bool) -> bytes:
    if not password:
        return data
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for p in PdfReader(io.BytesIO(data)).pages:
        w.add_page(p)
    w.encrypt(password, algorithm="AES-256" if aes else "RC4-128")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


# ------------------------------------------------------------------ HDFC-like: no ruling lines, wrapped narration
def hdfc_pdf(rows: list[Row], opening: str = "50000.00", password: str | None = None, aes: bool = False,
             holder: str = "KAMBALOORI PRASANNA KUMAR", account: str = "50100012345678",
             period: str = "01/11/2026 To : 30/11/2026", rows_per_page: int = 12) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    X = {"date": 30, "nar": 78, "ref": 268, "vdt": 352, "wd": 455, "dep": 515, "bal": 580}

    def page_header(first: bool):
        y = H - 40
        c.setFont("Helvetica-Bold", 11)
        c.drawString(30, y, "HDFC BANK Limited")
        c.setFont("Helvetica", 8)
        if first:
            c.drawString(30, y - 14, f"MR {holder}")
            c.drawString(30, y - 26, "FLAT 12 GREEN APARTMENTS HYDERABAD")
            c.drawString(330, y - 14, f"Account No : {account}")
            c.drawString(330, y - 26, f"Statement From : {period}")
        y -= 50
        c.setFont("Helvetica-Bold", 7.5)
        c.drawString(X["date"], y, "Date")
        c.drawString(X["nar"], y, "Narration")
        c.drawString(X["ref"], y, "Chq./Ref.No.")
        c.drawString(X["vdt"], y, "Value Dt")
        c.drawRightString(X["wd"], y, "Withdrawal Amt.")
        c.drawRightString(X["dep"], y, "Deposit Amt.")
        c.drawRightString(X["bal"], y, "Closing Balance")
        return y - 14

    y = page_header(True)
    c.setFont("Helvetica", 7.5)
    for i, (r, bal) in enumerate(with_balances(rows, opening)):
        if i and i % rows_per_page == 0:
            c.showPage()
            y = page_header(False)
            c.setFont("Helvetica", 7.5)
        parts = r.narration.split("\n")
        c.drawString(X["date"], y, r.date)
        c.drawString(X["nar"], y, parts[0])
        c.drawString(X["ref"], y, r.ref)
        c.drawString(X["vdt"], y, r.date)
        if r.debit:
            c.drawRightString(X["wd"], y, f"{Decimal(r.debit):,.2f}")
        if r.credit:
            c.drawRightString(X["dep"], y, f"{Decimal(r.credit):,.2f}")
        c.drawRightString(X["bal"], y, bal)
        for extra in parts[1:]:
            y -= 9
            c.drawString(X["nar"], y, extra)
        y -= 12
    y -= 20
    c.setFont("Helvetica-Bold", 8)
    c.drawString(30, y, "STATEMENT SUMMARY :-")
    c.setFont("Helvetica", 7.5)
    c.drawString(30, y - 12, "Opening Balance Dr Count Cr Count Debits Credits Closing Bal")
    c.drawString(30, y - 24, f"{Decimal(opening):,.2f} 3 2 1,000.00 2,000.00 51,000.00")
    c.save()
    return _encrypt(buf.getvalue(), password, aes)


# ------------------------------------------------------------------ ICICI-like: ruled table, multi-line cells
def icici_pdf(rows: list[Row], opening: str = "20000.00", password: str | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20, rightMargin=20)
    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=7, leading=8)
    head = [Paragraph(t, small) for t in ("S No.", "Value Date", "Transaction Date", "Cheque Number",
                                          "Transaction Remarks", "Withdrawal Amount (INR )",
                                          "Deposit Amount (INR )", "Balance (INR )")]
    data = [head]
    for i, (r, bal) in enumerate(with_balances(rows, opening), 1):
        d = r.date[:6] + "20" + r.date[6:]
        data.append([str(i), d, d, r.ref or "-", Paragraph(r.narration.replace("\n", " "), small),
                     f"{Decimal(r.debit):,.2f}" if r.debit else "0.00",
                     f"{Decimal(r.credit):,.2f}" if r.credit else "0.00", bal])
    t = Table(data, colWidths=[24, 50, 52, 78, 160, 58, 58, 62], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 7),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story = [Paragraph("ICICI Bank Limited - Detailed Statement", st["Heading3"]),
             Paragraph("Name: K Prasanna Kumar", small),
             Paragraph("Account Number: XXXXXXXX4321 (INR) - SAVINGS", small),
             Paragraph("Transactions List - Transaction Period: From 01/11/2026 To 30/11/2026", small),
             Spacer(1, 8), t]
    doc.build(story)
    return _encrypt(buf.getvalue(), password, False)


# ------------------------------------------------------------------ credit card statement (Cr suffix)
def card_pdf(items: list[tuple[str, str, str]], with_header: bool = True, password: str | None = None) -> bytes:
    """items: (date dd/mm/yyyy, details, amount like '1,299.00' or '5,000.00 Cr')"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    y = H - 40
    c.setFont("Helvetica-Bold", 11)
    c.drawString(30, y, "SBI Card - Credit Card Statement")
    c.setFont("Helvetica", 8)
    c.drawString(30, y - 14, "Name : K PRASANNA KUMAR")
    c.drawString(30, y - 26, "Credit Card Number : 4375 XXXX XXXX 9876")
    c.drawString(330, y - 14, "Payment Due Date : 20/12/2026")
    c.drawString(330, y - 26, "Total Amount Due : 12,345.00   Minimum Amount Due : 620.00")
    y -= 60
    if with_header:
        c.setFont("Helvetica-Bold", 8)
        c.drawString(30, y, "Date")
        c.drawString(100, y, "Transaction Details")
        c.drawRightString(560, y, "Amount (in Rs.)")
        y -= 14
    c.setFont("Helvetica", 8)
    for d, details, amt in items:
        c.drawString(30, y, d)
        c.drawString(100, y, details)
        c.drawRightString(560, y, amt)
        y -= 13
    c.save()
    return _encrypt(buf.getvalue(), password, False)


# ------------------------------------------------------------------ CSV / XLSX exports
def statement_csv(rows: list[Row], opening: str = "10000.00") -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Kotak Mahindra Bank"])
    w.writerow(["Account No.", "XXXXXX5555"])
    w.writerow([])
    w.writerow(["Sl. No.", "Transaction Date", "Value Date", "Description", "Chq / Ref No.", "Amount", "Dr / Cr",
                "Balance"])
    for i, (r, bal) in enumerate(with_balances(rows, opening), 1):
        d = r.date[:6] + "20" + r.date[6:]
        amt = r.debit or r.credit
        w.writerow([i, d, d, r.narration.replace("\n", " "), r.ref, amt, "DR" if r.debit else "CR",
                    bal.replace(",", "")])
    return out.getvalue().encode()


def statement_xlsx(rows: list[Row], opening: str = "10000.00", password: str | None = None) -> bytes:
    from datetime import datetime

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Axis Bank Ltd - Account Statement"])
    ws.append(["Account Number", "917010012347777"])
    ws.append([])
    ws.append(["Tran Date", "CHQNO", "PARTICULARS", "DR", "CR", "BAL"])
    for r, bal in with_balances(rows, opening):
        ws.append([datetime.strptime(r.date, "%d/%m/%y"), r.ref or None, r.narration.replace("\n", " "),
                   float(r.debit) if r.debit else None, float(r.credit) if r.credit else None,
                   float(bal.replace(",", ""))])
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    if password:
        from msoffcrypto.format.ooxml import OOXMLFile

        enc = io.BytesIO()
        f = OOXMLFile(io.BytesIO(data))
        f.encrypt(password, enc)
        data = enc.getvalue()
    return data


SAMPLE_ROWS = [
    Row("03/11/26", "UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099-\n632811112222-PAYMENT FOR ORDER", "0000632811112222",
        debit="450.00"),
    Row("05/11/26", "NEFT CR-ACME0000001-ACME TECH\nNOLOGIES PVT LTD-SALARY NOV 2026", "N309261234567",
        credit="85000.00"),
    Row("07/11/26", "POS 416021XXXXXX1234 AMAZON PAY INDIA", "000000000000", debit="1299.00"),
    Row("10/11/26", "UPI-RAHUL SHARMA-RAHUL.S@OKHDFC-\nHDFC0001234-632899990000-RENT SHARE", "0000632899990000",
        debit="12000.00"),
    Row("12/11/26", "ATW-416021XXXXXX1234-S1ANMU12-HYDERABAD", "000000000000", debit="2000.00"),
    Row("15/11/26", "UPI-BIGBASKET-BIGBASKET@YBL-YESB0YBLUPI-\n632855556666-GROCERIES", "0000632855556666",
        debit="2310.50"),
]
