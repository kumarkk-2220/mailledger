"""Low-priority LLM queue: (1) extraction fallback for low-confidence mails, (2) category classification.

Runs one item at a time; syncs never wait for it. If the LLM server is down the queue simply waits.
"""
from __future__ import annotations

import logging
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, for_user
from app.db.models import Category, JobRun, MailAccount, RawEmail, Transaction, User, utcnow
from app.llm.client import LlmClient, LlmError, LlmUnavailable
from app.llm.tasks import llm_classify, llm_extract
from app.parsing.filters import MailFilter
from app.parsing.pipeline import Extractor
from app.parsing.types import NormalizedEmail
from app.sync.ingest import Ingestor
from app.categorization.pipeline import txn_text

log = logging.getLogger(__name__)


def _email_from_raw(raw: RawEmail) -> NormalizedEmail:
    return NormalizedEmail(
        provider_message_id=raw.provider_message_id, internet_message_id=raw.internet_message_id, folder=raw.folder,
        from_address=raw.from_address or "", from_name=raw.from_name, to_header=raw.to_header,
        subject=raw.subject or "", received_at=raw.received_at, body_text=raw.body_text or "",
        body_hash=raw.body_hash or "",
    )


def process_llm_queue(session: Session, settings: Settings) -> dict[str, int]:
    if not settings.llm.enabled:
        return {}
    counts = {"extracted": 0, "not_txn": 0, "extract_failed": 0, "categorized": 0, "unassigned": 0}
    batch = settings.categorization.llm.batch_size
    started = time.perf_counter()
    client = LlmClient(settings.llm)
    touched_users: set[int] = set()
    try:
        # ---- 1. extraction fallback
        raws = list(session.scalars(select(RawEmail).where(RawEmail.parse_status == "llm_pending")
                                    .order_by(RawEmail.id).limit(batch)))
        for raw in raws:
            user = session.get(User, raw.user_id)
            us = for_user(settings, user.settings)
            account = session.get(MailAccount, raw.mail_account_id)
            mail_filter = MailFilter(us)
            email = _email_from_raw(raw)
            sender = mail_filter.sender(email.from_address)
            try:
                txn = llm_extract(client, email, sender, us.app.timezone, us.parsing.date_dayfirst)
            except LlmUnavailable:
                raise
            except LlmError as exc:
                raw.parse_status, raw.parse_error = "needs_review", f"LLM extraction failed: {exc}"[:2000]
                counts["extract_failed"] += 1
                continue
            if txn is None:
                raw.parse_status, raw.parse_error = "ignored", "LLM: not a transaction"
                counts["not_txn"] += 1
                continue
            ingestor = Ingestor(session, user, us, Extractor(us, mail_filter))
            with session.begin_nested():
                ingestor.record(account, raw, email, txn, raw.ownership_status or "unverified")
            counts["extracted"] += 1
            touched_users.add(user.id)
            session.commit()

        # ---- 2. classification
        txns = list(session.scalars(select(Transaction).where(Transaction.needs_llm_category.is_(True))
                                    .order_by(Transaction.id).limit(batch)))
        cat_cache: dict[int, list[Category]] = {}
        for t in txns:
            user = session.get(User, t.user_id)
            us = for_user(settings, user.settings)
            if t.user_category_id or not us.categorization.llm.enabled:
                t.needs_llm_category = False
                continue
            cats = cat_cache.setdefault(t.user_id, list(session.scalars(
                select(Category).where(Category.user_id == t.user_id).order_by(Category.name))))
            amount = f"{t.currency} {t.amount} {t.direction}"
            res = llm_classify(client, [(c.name, c.hints or []) for c in cats],
                               f"{amount}; {t.instrument_type}; {txn_text(t)}")
            cat = next((c for c in cats if c.name == res.category), None)
            if cat and res.confidence >= us.categorization.llm.min_confidence:
                t.set_auto_category(cat.id, "llm", round(res.confidence, 2))
                counts["categorized"] += 1
            else:
                counts["unassigned"] += 1
            t.needs_llm_category = False
            touched_users.add(t.user_id)
            session.commit()
    except LlmUnavailable as exc:
        session.rollback()
        log.warning("LLM queue paused: %s", exc)
        counts["unavailable"] = 1
    finally:
        client.close()

    for uid in touched_users:
        u = session.get(User, uid)
        u.data_version = (u.data_version or 0) + 1
    if any(v for k, v in counts.items() if k != "unavailable"):
        session.add(JobRun(job_type="categorize", trigger="scheduled", status="success", started_at=utcnow(),
                           finished_at=utcnow(), duration_ms=int((time.perf_counter() - started) * 1000),
                           summary=counts))
    session.commit()
    return counts
