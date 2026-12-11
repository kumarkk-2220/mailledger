"""End-to-end sync against real Postgres with an in-memory mailbox."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest
from sqlalchemy import func, select

from app.core.security import encrypt_json
from app.db.models import (
    Category, CategoryChange, Instrument, JobRun, JobRunAccount, MailAccount, RawEmail, Transaction,
)
from app.services import analytics
from app.services.analytics import Filters
from app.services.categories import set_user_category
from app.sync.orchestrator import SyncService, enqueue_sync
from tests.fake_mailbox import FakeMailbox
from tests.helpers import build_mime

NOW = datetime.now(timezone.utc)


def at(hours_ago: float) -> str:
    return format_datetime(NOW - timedelta(hours=hours_ago))


def hdfc_upi(amount: str, vpa: str, merchant: str, ref: str, hours_ago: float, name: str = "Prasanna Kumar") -> bytes:
    d = (NOW - timedelta(hours=hours_ago)).strftime("%d-%m-%y")
    body = (f"Dear {name},\n\nRs.{amount} has been debited from account **1234 to VPA {vpa} {merchant} on {d}. "
            f"Your UPI transaction reference number is {ref}.\n")
    return build_mime("alerts@hdfcbank.net", "You have done a UPI txn", body, at(hours_ago))


def newsletter(hours_ago: float) -> bytes:
    return build_mime("news@shop.example", "Big sale!", "Up to 50% off", at(hours_ago))


@pytest.fixture()
def account(session, user):
    acc = MailAccount(user_id=user.id, provider="imap", auth_type="app_password", email_address="me@example.com",
                      credentials_enc=encrypt_json({"username": "x", "password": "y"}), sync_cursor={})
    session.add(acc)
    session.commit()
    return acc


def run_sync(session, settings, user, box: FakeMailbox, trigger="scheduled") -> JobRun:
    job = enqueue_sync(session, user.id, trigger)
    return SyncService(session, settings, connector_factory=lambda acc, st: box).run_job(job)


def txn_count(session) -> int:
    return session.scalar(select(func.count()).select_from(Transaction))


def test_incremental_sync_noon_then_4pm(session, settings, user, account):
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "600000000001", hours_ago=6))
    box.add(newsletter(5))
    job = run_sync(session, settings, user, box)
    assert job.status == "success", job.error
    assert txn_count(session) == 1
    stat = session.scalar(select(JobRunAccount).where(JobRunAccount.job_run_id == job.id))
    assert (stat.emails_matched, stat.txns_created) == (1, 1)
    assert account.sync_cursor == {"last_seq": 2}

    # 4 PM transaction arrives later -> exactly one new row
    box.add(hdfc_upi("1,250.00", "zepto@ybl", "ZEPTO", "600000000002", hours_ago=1))
    fetches_before = box.fetches
    job2 = run_sync(session, settings, user, box)
    assert txn_count(session) == 2
    assert box.fetches - fetches_before == 1  # only the unseen mail body was downloaded
    stat2 = session.scalar(select(JobRunAccount).where(JobRunAccount.job_run_id == job2.id))
    assert stat2.txns_created == 1 and stat2.cursor_before == {"last_seq": 2} and stat2.cursor_after == {"last_seq": 3}

    # idempotent re-run
    run_sync(session, settings, user, box)
    assert txn_count(session) == 2

    t = session.scalar(select(Transaction).where(Transaction.reference_no == "600000000002"))
    assert str(t.amount) == "1250.00" and t.instrument_type == "UPI" and t.account_last4 == "1234"
    assert t.bank_name == "HDFC Bank" and t.upi_vpa == "zepto@ybl" and t.ownership_status == "verified"
    assert t.email_body_text.startswith("Dear Prasanna Kumar") and t.email_description.startswith("Rs.1,250.00")
    inst = session.get(Instrument, t.instrument_id)
    assert (inst.instrument_type, inst.last4, inst.owner_verified) == ("BANK_ACCOUNT", "1234", True)


def test_lookback_recovers_missed_mail_and_trash_is_not_duplicated(session, settings, user, account):
    box = FakeMailbox()
    first = box.add(hdfc_upi("99.00", "uber@axis", "UBER", "600000000010", hours_ago=30))
    run_sync(session, settings, user, box)
    assert txn_count(session) == 1

    # user deletes the mail -> it reappears in Trash under a new id; must not create a duplicate
    box.move_to_trash(first)
    # a mail that the cursor skipped (e.g. delivered late with an old seq) is caught by the look-back window
    late = hdfc_upi("300.00", "irctc@sbi", "IRCTC", "600000000011", hours_ago=48)
    box.add(late, folder="Trash")
    account.sync_cursor = {"last_seq": 99}  # simulate cursor already past these messages
    session.commit()
    job = run_sync(session, settings, user, box)
    assert job.status == "success"
    assert txn_count(session) == 2
    raw_trash = session.scalars(select(RawEmail).where(RawEmail.folder == "Trash")).all()
    assert len(raw_trash) == 1  # the moved copy was recognised by Message-ID and never stored again


def test_emails_for_someone_else_are_skipped_and_claimable(session, settings, user, account):
    from app.api.routes_transactions import claim_email
    from app.api.schemas import ClaimIn

    box = FakeMailbox()
    box.add(hdfc_upi("500.00", "x@ybl", "SHOP", "600000000020", hours_ago=3, name="Ramesh Babu"))
    box.add(hdfc_upi("700.00", "y@ybl", "SHOP", "600000000021", hours_ago=2, name="K Prasanna Kumar"))
    job = run_sync(session, settings, user, box)
    stat = job.accounts[0]
    assert stat.not_owner == 1 and stat.txns_created == 1
    raw = session.scalar(select(RawEmail).where(RawEmail.parse_status == "not_owner"))
    assert raw.addressee_name == "Ramesh Babu"

    res = claim_email(raw.id, ClaimIn(add_name_as_alias=True), user, settings, session)
    assert res["status"] == "created" and txn_count(session) == 2
    assert "Ramesh Babu" in user.name_aliases


def test_bank_and_upi_app_mail_for_same_payment_are_merged(session, settings, user, account):
    box = FakeMailbox()
    box.add(hdfc_upi("250.00", "cafe@okaxis", "CAFE", "612345678901", hours_ago=2))
    gpay = build_mime("googlepay-noreply@google.com", "You paid Cafe Coffee",
                      "Hi Prasanna,\nYou paid Cafe Coffee Day ₹250.00\nUPI transaction ID: 612345678901\n", at(2))
    box.add(gpay)
    job = run_sync(session, settings, user, box)
    assert job.accounts[0].duplicates == 1
    t = session.scalar(select(Transaction))
    assert txn_count(session) == 1 and t.source_count == 2


def test_category_override_is_stored_and_learned(session, settings, user, account):
    box = FakeMailbox()
    box.add(hdfc_upi("120.00", "chaipoint@icici", "CHAIPOINT", "600000000030", hours_ago=10))
    run_sync(session, settings, user, box)
    t = session.scalar(select(Transaction))
    assert t.is_unassigned and t.category_id is None and t.auto_category_source == "none"

    food = session.scalar(select(Category).where(Category.user_id == user.id, Category.name == "Food & Dining"))
    set_user_category(session, user, settings, t, food.id, apply_to_merchant=False)
    session.commit()
    assert t.user_category_id == food.id and not t.is_unassigned
    assert session.scalar(select(func.count()).select_from(CategoryChange)) == 1

    box.add(hdfc_upi("80.00", "chaipoint@icici", "CHAIPOINT", "600000000031", hours_ago=1))
    run_sync(session, settings, user, box)
    t2 = session.scalar(select(Transaction).where(Transaction.reference_no == "600000000031"))
    assert t2.category_id == food.id and t2.auto_category_source == "history"


def test_seed_rules_categorize_known_merchants(session, settings, user, account):
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "600000000040", hours_ago=4))
    run_sync(session, settings, user, box)
    t = session.scalar(select(Transaction))
    cat = session.get(Category, t.category_id)
    assert cat.name == "Food & Dining" and t.auto_category_source == "rule"


def test_auth_failure_marks_mailbox(session, settings, user, account):
    from app.connectors.base import AuthError

    class Broken(FakeMailbox):
        def list_new(self, cursor, since):
            raise AuthError("token revoked")

    job = run_sync(session, settings, user, Broken())
    session.refresh(account)
    assert job.status == "failed" and account.status == "auth_required" and account.consecutive_failures == 1


def test_analytics_grouping(session, settings, user, account):
    box = FakeMailbox()
    box.add(hdfc_upi("100.00", "a@ybl", "A", "600000000050", hours_ago=2))
    box.add(hdfc_upi("200.00", "b@ybl", "B", "600000000051", hours_ago=3))
    run_sync(session, settings, user, box)
    s = analytics.summary(session, user.id, Filters(include_transfers=True), "UTC")
    assert s["spent"] == 300.0 and s["count"] == 2 and s["unassigned"] == 2
    for g in ("week", "month", "quarter", "year"):
        ts = analytics.timeseries(session, user.id, Filters(), "UTC", g, "category", 4)
        assert sum(sum(p["values"].values()) for p in ts["periods"]) == 300.0
    q = analytics.timeseries(session, user.id, Filters(), "UTC", "quarter", "none", 4)
    assert q["periods"][0]["label"].startswith("Q") and "FY" in q["periods"][0]["label"]
    b = analytics.breakdown(session, user.id, Filters(direction="debit"), "UTC", "instrument_type")
    assert b[0]["key"] == "UPI" and b[0]["amount"] == 300.0
