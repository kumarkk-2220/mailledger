"""Statement import: reading (PDF/CSV/XLSX, passwords), de-duplication against email alerts and earlier
statements, the reverse merge (alert after statement), undo, and the HTTP flow."""
from __future__ import annotations

import base64
import io
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.db.models import JobRun, RawEmail, StatementImport, Transaction
from app.statements.parse import parse_document
from app.statements.readers import read_document
from app.statements.service import StatementService
from app.statements.spec import load_spec
from app.statements.types import StatementError
from tests.statement_fixtures import (
    SAMPLE_ROWS, Row, card_pdf, hdfc_pdf, icici_pdf, statement_csv, statement_xlsx,
)
from tests.test_sync import NOW, account, hdfc_upi, run_sync, txn_count  # noqa: F401 - fixtures
from tests.fake_mailbox import FakeMailbox


@pytest.fixture(scope="module")
def spec():
    from app.core.config import load_settings

    st = load_settings()
    return load_spec(st.path(st.statements.formats_file))


def parse(data: bytes, name: str, spec, password: str | None = None):
    return parse_document(read_document(data, name, password, 150), spec)


# ------------------------------------------------------------------ reading
@pytest.mark.parametrize("label,data,name,password,engine,bank,last4", [
    ("hdfc rc4", hdfc_pdf(SAMPLE_ROWS, password="DOB0101"), "s.pdf", "DOB0101", "layout", "HDFC Bank", "5678"),
    ("hdfc aes256", hdfc_pdf(SAMPLE_ROWS, password="pan1234", aes=True), "s.pdf", "pan1234", "layout",
     "HDFC Bank", "5678"),
    ("hdfc 3 pages", hdfc_pdf(SAMPLE_ROWS * 3, rows_per_page=7), "s.pdf", None, "layout", "HDFC Bank", "5678"),
    ("icici ruled", icici_pdf(SAMPLE_ROWS), "s.pdf", None, "table", "ICICI Bank", "4321"),
    ("kotak csv", statement_csv(SAMPLE_ROWS), "s.csv", None, "sheet", "Kotak Mahindra Bank", "5555"),
    ("axis xlsx locked", statement_xlsx(SAMPLE_ROWS, password="xl9"), "s.xlsx", "xl9", "sheet", "Axis Bank", "7777"),
])
def test_reads_bank_statements(label, data, name, password, engine, bank, last4, spec):
    p = parse(data, name, spec, password)
    n = len(SAMPLE_ROWS) * (3 if "3 pages" in label else 1)
    assert (p.engine, p.bank_name, p.last4, p.kind) == (engine, bank, last4, "account"), label
    assert len(p.entries) == n
    assert p.balance_checked == n - 1 and p.balance_ok == n - 1  # every running balance adds up
    first = p.entries[0]
    assert (first.direction, first.amount, first.instrument_type) == ("debit", Decimal("450.00"), "UPI")
    assert (first.upi_vpa, first.reference_no, first.merchant_raw) == ("swiggy@icici", "632811112222", "SWIGGY")
    salary = p.entries[1]
    assert (salary.direction, salary.amount) == ("credit", Decimal("85000.00"))
    assert salary.merchant_raw.startswith("ACME TECH")  # IFSC and NEFT/CR tokens are skipped
    assert "NOLOGIES" in salary.description  # wrapped narration lines are joined onto their row
    pos = p.entries[2]
    assert (pos.instrument_type, pos.card_last4, pos.merchant_raw) == ("DEBIT_CARD", "1234", "AMAZON PAY INDIA")
    assert p.entries[4].merchant_raw == "ATM CASH WITHDRAWAL"


def test_reads_card_statement_with_and_without_headings(spec):
    items = [("02/11/2026", "SWIGGY BANGALORE", "450.00"), ("04/11/2026", "PAYMENT RECEIVED - THANK YOU", "5,000.00 Cr"),
             ("06/11/2026", "AMAZON PAY INDIA", "1,299.00")]
    for with_header, engine in ((True, "layout"), (False, "lines")):
        p = parse(card_pdf(items, with_header=with_header), "c.pdf", spec)
        assert (p.engine, p.kind, p.bank_name, p.last4) == (engine, "credit_card", "SBI Card", "9876")
        assert [(e.direction, str(e.amount)) for e in p.entries] == [
            ("debit", "450.00"), ("credit", "5000.00"), ("debit", "1299.00")]
        assert all(e.instrument_type == "CREDIT_CARD" for e in p.entries)
        assert p.holder_name == "K PRASANNA KUMAR"


def test_password_prompts(spec):
    locked = hdfc_pdf(SAMPLE_ROWS, password="right")
    with pytest.raises(StatementError) as e:
        read_document(locked, "s.pdf", None, 150)
    assert e.value.code == "password_required"
    with pytest.raises(StatementError) as e:
        read_document(locked, "s.pdf", "wrong", 150)
    assert e.value.code == "wrong_password"
    xl = statement_xlsx(SAMPLE_ROWS, password="right")
    with pytest.raises(StatementError) as e:
        read_document(xl, "s.xlsx", None, 150)
    assert e.value.code == "password_required"
    with pytest.raises(StatementError) as e:
        read_document(xl, "s.xlsx", "nope", 150)
    assert e.value.code == "wrong_password"


def test_scanned_pdf_is_explained():
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(50, 50, 200, 200, fill=1)  # an "image" page: no text layer
    c.save()
    with pytest.raises(StatementError) as e:
        read_document(buf.getvalue(), "scan.pdf", None, 150)
    assert e.value.code == "no_text"


# ------------------------------------------------------------------ de-duplication / upsert
def d(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%d/%m/%y")


def upi(days_ago: int, name: str, vpa: str, ref: str, amount: str) -> Row:
    return Row(d(days_ago), f"UPI-{name}-{vpa.upper()}-ICIC0000001-\n{ref}-PAYMENT", "0000" + ref, debit=amount)


def recent_rows() -> list[Row]:
    return [
        Row(d(5), "NEFT CR-ACME0000001-ACME TECH\nNOLOGIES PVT LTD-SALARY", "N3092612345", credit="85000.00"),
        upi(3, "SWIGGY", "swiggy@icici", "632811112222", "450.00"),
        Row(d(2), "POS 416021XXXXXX9999 AMAZON PAY INDIA", "000000000000", debit="1299.00"),
    ]


def statement(rows: list[Row], opening: str = "50000.00", password: str | None = None) -> bytes:
    # account ending 1234 - the same account the HDFC alerts in test_sync mention ("account **1234")
    return hdfc_pdf(rows, opening=opening, account="50100012341234", password=password)


def test_statement_upserts_against_email_alerts(session, settings, user, account):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "632811112222", hours_ago=72))
    run_sync(session, settings, user, box)
    assert txn_count(session) == 1
    alert = session.scalar(select(Transaction))

    svc = StatementService(session, user, settings)
    nov = statement(recent_rows())
    imp = svc.preview("nov.pdf", nov, None)
    status = {r.description.split("-")[0]: (r.status, r.match_reason) for r in imp.rows}
    assert status["UPI"] == ("matched", "Same reference number")
    assert status["NEFT CR"][0] == "new" and status["POS 416021XXXXXX9999 AMAZON PAY INDIA"][0] == "new"
    assert imp.counts["new"] == 2 and imp.counts["matched"] == 1
    assert imp.holder_matches is True and imp.last4 == "1234"
    assert txn_count(session) == 1  # preview writes nothing to the ledger

    assert svc.commit(imp, set()) == {"created": 2, "merged": 1, "duplicate": 0, "skipped": 0}
    session.commit()
    assert txn_count(session) == 3
    session.refresh(alert)
    assert alert.statement_verified and alert.source_count == 2 and alert.balance_after == Decimal("134550.00")
    added = session.scalars(select(Transaction).where(Transaction.origin == "statement")).all()
    assert {(t.direction, t.time_known, t.account_last4) for t in added} == {
        ("credit", False, "1234"), ("debit", False, "1234")}
    amazon = next(t for t in added if t.amount == Decimal("1299.00"))
    assert (amazon.instrument_type, amazon.card_last4, amazon.merchant_normalized) == (
        "DEBIT_CARD", "9999", "AMAZON PAY")
    job = session.scalar(select(JobRun).where(JobRun.job_type == "statement"))
    assert job.trigger == "manual" and job.summary["created"] == 2

    # the very same file again: everything is already there
    again = svc.preview("nov.pdf", nov, None)
    assert again.counts["duplicate"] == 3 and "exact file" in again.warnings[0]
    assert svc.commit(again, set())["created"] == 0
    session.commit()
    assert txn_count(session) == 3

    # an overlapping statement (custom date range): 2 old lines + 1 new one -> only the new one is added
    rows = recent_rows()
    overlap = [rows[1], rows[2], upi(1, "ZEPTO", "zepto@ybl", "632877776666", "349.00")]
    opening = str(Decimal("50000.00") + Decimal("85000.00"))  # balance after the salary line
    imp3 = svc.preview("custom.pdf", statement(overlap, opening=opening), None)
    assert [r.status for r in imp3.rows] == ["duplicate", "duplicate", "new"]
    svc.commit(imp3, set())
    session.commit()
    assert txn_count(session) == 4


def test_alert_after_statement_merges_into_it(session, settings, user, account):  # noqa: F811
    svc = StatementService(session, user, settings)
    imp = svc.preview("s.pdf", statement([upi(2, "CHAIPOINT", "chai@icici", "632800000777", "120.00")]), None)
    svc.commit(imp, set())
    session.commit()
    row = session.scalar(select(Transaction))
    assert row.time_known is False and row.raw_email_id is None

    box = FakeMailbox()
    box.add(hdfc_upi("120.00", "chai@icici", "CHAIPOINT", "632800000777", hours_ago=48))
    run_sync(session, settings, user, box)
    assert txn_count(session) == 1  # the alert enriched the statement row instead of adding a second one
    session.refresh(row)
    assert row.time_known is True and row.raw_email_id is not None and row.source_count == 2
    assert session.scalar(select(RawEmail.parse_status)) == "duplicate"


def test_same_amount_twice_a_day_stays_twice(session, settings, user, account):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("10.00", "tea@icici", "TEA STALL", "632800000001", hours_ago=24))
    run_sync(session, settings, user, box)
    rows = [upi(1, "TEA STALL", "tea@icici", "632800000001", "10.00"),
            upi(1, "TEA STALL", "tea@icici", "632800000002", "10.00")]
    svc = StatementService(session, user, settings)
    imp = svc.preview("s.pdf", statement(rows), None)
    assert sorted(r.status for r in imp.rows) == ["matched", "new"]
    svc.commit(imp, set())
    session.commit()
    assert txn_count(session) == 2


def test_skip_rows_and_undo(session, settings, user, account):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "632811112222", hours_ago=72))
    run_sync(session, settings, user, box)
    svc = StatementService(session, user, settings)
    imp = svc.preview("nov.pdf", statement(recent_rows()), None)
    salary = next(r for r in imp.rows if r.direction == "credit")
    result = svc.commit(imp, {salary.id})
    session.commit()
    assert result == {"created": 1, "merged": 1, "duplicate": 0, "skipped": 1}
    assert txn_count(session) == 2

    assert svc.undo(imp) == {"removed": 1, "unlinked": 1}
    session.commit()
    assert txn_count(session) == 1
    alert = session.scalar(select(Transaction))
    assert alert.statement_verified is False and alert.source_count == 1
    assert imp.status == "undone"
    # after an undo the same file imports cleanly again
    again = svc.preview("nov.pdf", statement(recent_rows()), None)
    assert sorted(r.status for r in again.rows) == ["matched", "new", "new"]


def test_correcting_the_account_rematches(session, settings, user, account):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "632811112222", hours_ago=72))
    run_sync(session, settings, user, box)
    svc = StatementService(session, user, settings)
    imp = svc.preview("nov.pdf", hdfc_pdf(recent_rows(), account="50100099990000"), None)
    assert imp.last4 == "0000" and imp.counts["matched"] == 0  # the alert was for account 1234
    svc.update_context(imp, None, None, "1234", None)
    assert imp.counts["matched"] == 1


# ------------------------------------------------------------------ HTTP
@pytest.fixture()
def client(session):
    from fastapi.testclient import TestClient

    from app.main import create_app

    c = TestClient(create_app())
    c.post("/api/auth/register", json={"email": "me@example.com", "password": "correct horse battery",
                                       "full_name": "Kambaloori Prasanna Kumar"})
    return c


def test_http_flow(client, session):
    data = statement(recent_rows(), password="Kumar0101")
    body = {"file_name": "nov.pdf", "content_base64": base64.b64encode(data).decode()}
    r = client.post("/api/statements/preview", json=body)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "password_required"
    r = client.post("/api/statements/preview", json={**body, "password": "nope"})
    assert r.json()["detail"]["code"] == "wrong_password"
    r = client.post("/api/statements/preview", json={**body, "password": "Kumar0101"})
    assert r.status_code == 201, r.text
    prev = r.json()
    assert prev["status"] == "preview" and prev["was_encrypted"] and len(prev["rows"]) == 3
    assert "Kumar0101" not in r.text  # the password is never echoed or stored
    sid = prev["id"]

    r = client.patch(f"/api/statements/{sid}", json={"bank_name": "HDFC Bank", "last4": "1234"})
    assert r.status_code == 200 and r.json()["last4"] == "1234"
    assert client.post("/api/statements/preview", data=b"x", headers={"content-type": "text/plain"}).status_code == 415

    skip = prev["rows"][0]["id"]
    r = client.post(f"/api/statements/{sid}/commit", json={"exclude_row_ids": [skip]})
    assert r.status_code == 200 and r.json()["counts"]["created"] == 2
    page = client.get("/api/transactions").json()
    assert page["total"] == 2 and all(t["origin"] == "statement" and not t["time_known"] for t in page["items"])
    detail = client.get(f"/api/transactions/{page['items'][0]['id']}").json()
    assert detail["statement_sources"][0]["file_name"] == "nov.pdf"
    assert client.post(f"/api/statements/{sid}/commit", json={}).status_code == 422  # already imported
    assert [s["status"] for s in client.get("/api/statements").json()] == ["imported"]
    assert client.delete(f"/api/statements/{sid}").status_code == 422  # undo first

    r = client.post(f"/api/statements/{sid}/undo")
    assert r.status_code == 200 and r.json()["status"] == "undone"
    assert client.get("/api/transactions").json()["total"] == 0
    assert client.delete(f"/api/statements/{sid}").status_code == 204
    assert session.scalar(select(func.count()).select_from(StatementImport)) == 0


def test_paying_a_salary_is_not_income(session, settings, user, account):  # noqa: F811
    from app.db.models import Category

    rows = [Row(d(4), "NEFT CR-CITI0000001-ACME TECH-\nSALARY NOV", "CITIN2611", credit="90000.00"),
            Row(d(3), "IMPS-640099990002-SUNIL KUMAR-HDFC-\nMAID SALARY", "0000640099990002", debit="6000.00"),
            Row(d(2), "SMS CHARGES FOR QTR SEP26", "000000000000", debit="17.70")]
    svc = StatementService(session, user, settings)
    svc.commit(svc.preview("s.pdf", statement(rows), None), set())
    session.commit()
    cat = {c.id: c.name for c in session.scalars(select(Category))}
    got = {t.amount: cat.get(t.category_id) for t in session.scalars(select(Transaction))}
    assert got[Decimal("90000.00")] == "Salary"
    assert got[Decimal("6000.00")] != "Salary"  # money going out is never income
    assert got[Decimal("17.70")] == "Fees & Charges"
