"""LLM queue behaviour with a stubbed model (no Ollama needed)."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import Category, RawEmail, Transaction
from app.llm import client as llm_client
from app.llm.client import LlmUnavailable, parse_json_reply
from app.worker.llm_jobs import process_llm_queue
from tests.fake_mailbox import FakeMailbox
from tests.helpers import build_mime
from tests.test_sync import account, at, hdfc_upi, run_sync  # noqa: F401 - fixture re-use


@pytest.fixture()
def llm_settings(settings):
    data = settings.model_dump()
    data["llm"]["enabled"] = True
    return type(settings).model_validate(data)


def test_parse_json_reply_strips_thinking_and_fences():
    assert parse_json_reply('<think>hmm</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_reply('Sure! {"category": "Food & Dining", "confidence": 0.9}')["confidence"] == 0.9


def test_unassigned_txn_is_classified_by_llm(session, llm_settings, user, account, monkeypatch):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("640.00", "9988776655@ybl", "MYSTERY STORE", "600000000200", hours_ago=2))
    run_sync(session, llm_settings, user, box)
    t = session.scalar(select(Transaction))
    assert t.is_unassigned and t.needs_llm_category

    monkeypatch.setattr(llm_client.LlmClient, "chat_json",
                        lambda self, system, user_msg, schema=None: ({"category": "Groceries", "confidence": 0.82}, 0.1))
    counts = process_llm_queue(session, llm_settings)
    session.refresh(t)
    assert counts["categorized"] == 1
    assert session.get(Category, t.category_id).name == "Groceries" and t.auto_category_source == "llm"
    assert not t.needs_llm_category


def test_low_confidence_llm_answer_stays_unassigned(session, llm_settings, user, account, monkeypatch):  # noqa: F811
    box = FakeMailbox()
    box.add(hdfc_upi("10.00", "1234567890@ybl", "PERSON", "600000000201", hours_ago=2))
    run_sync(session, llm_settings, user, box)
    monkeypatch.setattr(llm_client.LlmClient, "chat_json",
                        lambda self, system, user_msg, schema=None: ({"category": "Shopping", "confidence": 0.3}, 0.1))
    process_llm_queue(session, llm_settings)
    t = session.scalar(select(Transaction))
    assert t.is_unassigned and not t.needs_llm_category


def test_llm_extraction_fallback_and_outage(session, llm_settings, user, account, monkeypatch):  # noqa: F811
    odd = build_mime("alerts@federalbank.co.in", "Alert", "Dear Prasanna Kumar,\nRs. 75 transaction recorded at TEA STALL.", at(1))
    box = FakeMailbox()
    box.add(odd)
    run_sync(session, llm_settings, user, box)
    raw = session.scalar(select(RawEmail))
    assert raw.parse_status == "llm_pending"

    def down(*a, **k):
        raise LlmUnavailable("connection refused")

    monkeypatch.setattr(llm_client.LlmClient, "chat_json", down)
    process_llm_queue(session, llm_settings)
    session.refresh(raw)
    assert raw.parse_status == "llm_pending"  # outage: item stays queued

    monkeypatch.setattr(llm_client.LlmClient, "chat_json", lambda self, s, u, schema=None: (
        {"is_transaction": True, "amount": 75, "direction": "debit", "instrument_type": "UPI",
         "merchant": "TEA STALL", "description": "Rs. 75 transaction recorded at TEA STALL."}, 0.2))
    process_llm_queue(session, llm_settings)
    session.refresh(raw)
    t = session.scalar(select(Transaction))
    assert raw.parse_status == "parsed" and str(t.amount) == "75.00" and t.parser_name.startswith("llm:")


def test_llm_hallucinated_amount_is_rejected(session, llm_settings, user, account, monkeypatch):  # noqa: F811
    box = FakeMailbox()
    box.add(build_mime("alerts@federalbank.co.in", "Alert", "Dear Prasanna Kumar,\nRs. 75 transaction recorded at TEA STALL.", at(1)))
    run_sync(session, llm_settings, user, box)
    monkeypatch.setattr(llm_client.LlmClient, "chat_json", lambda self, s, u, schema=None: (
        {"is_transaction": True, "amount": 7500, "direction": "debit"}, 0.2))
    process_llm_queue(session, llm_settings)
    raw = session.scalar(select(RawEmail))
    assert raw.parse_status == "needs_review" and "not found" in raw.parse_error
