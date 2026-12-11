"""Incremental mailbox sync with look-back reconciliation and per-mailbox job logging.

new mail     : connector cursor (Gmail historyId / Graph deltaLink / IMAP UID per folder incl. Trash)
reconcile    : every run re-lists the last `lookback_days` (ids only) and ingests anything unseen
idempotent   : (mailbox, provider id) + RFC Message-ID (mail moved to Trash) are never ingested twice
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.connectors.base import AuthError, MailConnector, MessageRef
from app.connectors.factory import build_connector
from app.core.config import Settings, for_user, get_settings
from app.core.security import encrypt_json
from app.db.models import JobRun, JobRunAccount, MailAccount, RawEmail, User, utcnow
from app.parsing.filters import MailFilter
from app.parsing.normalize import parse_mime
from app.parsing.pipeline import Extractor
from app.sync.ingest import Ingestor

log = logging.getLogger(__name__)

ConnectorFactory = Callable[[MailAccount, Settings], MailConnector]
_LOCK_NS = 7_000_000  # advisory-lock namespace for mailboxes
_COMMIT_EVERY = 25


def _chunks(items: list, n: int = 500):
    for i in range(0, len(items), n):
        yield items[i : i + n]


class MailboxLock:
    """Postgres session-level advisory lock on a dedicated connection (survives our intermediate commits)."""

    def __init__(self, session: Session, account_id: int):
        self.engine = session.get_bind()
        self.key = _LOCK_NS + account_id
        self.conn = None

    def acquire(self) -> bool:
        if self.engine.dialect.name != "postgresql":
            return True
        self.conn = self.engine.connect()
        ok = bool(self.conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": self.key}).scalar())
        if not ok:
            self.conn.close()
            self.conn = None
        return ok

    def release(self) -> None:
        if self.conn is not None:
            try:
                self.conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self.key})
                self.conn.commit()
            finally:
                self.conn.close()
                self.conn = None


class SyncService:
    def __init__(self, session: Session, settings: Settings | None = None,
                 connector_factory: ConnectorFactory | None = None):
        self.s = session
        self.global_settings = settings or get_settings()
        self.connector_factory = connector_factory or (lambda acc, st: build_connector(acc, st))

    # ------------------------------------------------------------------ jobs
    def run_job(self, job: JobRun) -> JobRun:
        """Execute a queued sync job for one user (all mailboxes) or a single mailbox."""
        job.status, job.started_at = "running", utcnow()
        self.s.commit()
        started = time.perf_counter()
        q = select(MailAccount).where(MailAccount.enabled.is_(True))
        if job.mail_account_id:
            q = q.where(MailAccount.id == job.mail_account_id)
        elif job.user_id:
            q = q.where(MailAccount.user_id == job.user_id)
        accounts = list(self.s.scalars(q.order_by(MailAccount.id)))
        results = []
        for account in accounts:
            results.append(self.sync_account(account, job))
        ok = sum(r.status == "success" for r in results)
        job.status = "success" if ok == len(results) else ("failed" if ok == 0 and results else "partial")
        job.finished_at = utcnow()
        job.duration_ms = int((time.perf_counter() - started) * 1000)
        job.summary = {
            "accounts": len(results),
            "txns_created": sum(r.txns_created for r in results),
            "merged": sum(r.duplicates for r in results),
            "not_owner": sum(r.not_owner for r in results),
            "parse_failures": sum(r.parse_failures for r in results),
        }
        errors = [r.error for r in results if r.error]
        job.error = "; ".join(errors)[:2000] if errors else None
        self.s.commit()
        return job

    # ------------------------------------------------------------------ one mailbox
    def sync_account(self, account: MailAccount, job: JobRun) -> JobRunAccount:
        user = self.s.get(User, account.user_id)
        settings = for_user(self.global_settings, user.settings)
        stat = JobRunAccount(job_run_id=job.id, mail_account_id=account.id, cursor_before=account.sync_cursor or {})
        self.s.add(stat)
        self.s.commit()
        lock = MailboxLock(self.s, account.id)
        if not lock.acquire():
            stat.status, stat.error, stat.finished_at = "skipped", "another sync is running for this mailbox", utcnow()
            self.s.commit()
            return stat

        now = datetime.now(timezone.utc)
        try:
            connector = self.connector_factory(account, settings)
            with connector:
                self._sync(connector, account, user, settings, stat, now)
            if connector.updated_credentials:
                account.credentials_enc = encrypt_json(connector.updated_credentials)
            account.status, account.last_error, account.consecutive_failures = "active", None, 0
            account.last_synced_at = now
            account.next_sync_at = now + timedelta(minutes=settings.sync.interval_minutes)
            stat.status = "success"
        except AuthError as exc:
            self.s.rollback()
            self._fail(account, stat, settings, f"Authentication failed - reconnect this mailbox. {exc}", auth=True)
        except Exception as exc:  # noqa: BLE001 - log and continue with other mailboxes
            log.exception("Sync failed for mailbox %s", account.id)
            self.s.rollback()
            self._fail(account, stat, settings, f"{type(exc).__name__}: {exc}")
        finally:
            lock.release()
        stat.finished_at = utcnow()
        user.data_version = (user.data_version or 0) + 1
        self.s.commit()
        return stat

    def _fail(self, account: MailAccount, stat: JobRunAccount, settings: Settings, msg: str, auth: bool = False) -> None:
        account = self.s.merge(account)
        self.s.add(stat)
        account.consecutive_failures += 1
        account.status = "auth_required" if auth else "error"
        account.last_error = msg[:2000]
        backoff = settings.sync.retry_backoff_minutes or [settings.sync.interval_minutes]
        delay = backoff[min(account.consecutive_failures - 1, len(backoff) - 1)]
        account.next_sync_at = datetime.now(timezone.utc) + timedelta(minutes=delay)
        stat.status, stat.error = "failed", msg[:2000]

    def _sync(self, conn: MailConnector, account: MailAccount, user: User, settings: Settings,
              stat: JobRunAccount, now: datetime) -> None:
        cfg = settings.sync
        mail_filter = MailFilter(settings)
        extractor = Extractor(settings, mail_filter)
        ingestor = Ingestor(self.s, user, settings, extractor)

        backfill_since = now - timedelta(days=cfg.initial_backfill_days)
        new_refs, new_cursor = conn.list_new(account.sync_cursor or {}, backfill_since)
        lookback_refs = conn.list_since(now - timedelta(days=cfg.lookback_days)) if cfg.lookback_days > 0 else []

        refs: dict[str, MessageRef] = {}
        for r in [*new_refs, *lookback_refs]:
            refs.setdefault(r.id, r)
        stat.emails_listed = len(refs)

        known: set[str] = set()
        for chunk in _chunks(list(refs)):
            known |= set(self.s.scalars(select(RawEmail.provider_message_id).where(
                RawEmail.mail_account_id == account.id, RawEmail.provider_message_id.in_(chunk))))
        unseen = [r for r in refs.values() if r.id not in known]
        conn.load_headers(unseen)

        msgids = [r.internet_message_id for r in unseen if r.internet_message_id]
        known_msgids: set[str] = set()
        for chunk in _chunks(msgids):
            known_msgids |= set(self.s.scalars(select(RawEmail.internet_message_id).where(
                RawEmail.user_id == user.id, RawEmail.internet_message_id.in_(chunk))))
        candidates = [
            r for r in unseen
            if r.from_address
            and (not r.internet_message_id or r.internet_message_id not in known_msgids)
            and mail_filter.header_candidate(r.from_address, r.subject or "")
        ]
        stat.emails_new = len(unseen)
        candidates.sort(key=lambda r: r.received_at or now)
        capped = len(candidates) > cfg.max_messages_per_run
        candidates = candidates[: cfg.max_messages_per_run]
        stat.emails_matched = len(candidates)

        seen_msgids: set[str] = set()
        for i, ref in enumerate(candidates, 1):
            if ref.internet_message_id and ref.internet_message_id in seen_msgids:
                continue  # same mail present in two folders in this run
            try:
                raw = conn.fetch_raw(ref)
                email = parse_mime(raw, ref.id, ref.folder, ref.received_at,
                                   settings.filters.footer_cut_patterns, cfg.retain_raw_email)
                if email.internet_message_id:
                    seen_msgids.add(email.internet_message_id)
                with self.s.begin_nested():
                    outcome = ingestor.ingest(account, email, mail_filter.sender(email.from_address))
            except AuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad mail must not stop the run
                log.warning("Failed to ingest %s: %s", ref.id, exc)
                stat.parse_failures += 1
                continue
            if outcome == "created":
                stat.txns_created += 1
            elif outcome == "merged":
                stat.duplicates += 1
            elif outcome == "not_owner":
                stat.not_owner += 1
            elif outcome == "ignored":
                stat.ignored += 1
            elif outcome == "needs_review":
                stat.parse_failures += 1
            if i % _COMMIT_EVERY == 0:  # progressive commits: the dashboard fills in during long backfills
                user.data_version = (user.data_version or 0) + 1
                self.s.commit()

        if not capped:  # when capped, keep the old cursor so the next run continues where this stopped
            account.sync_cursor = new_cursor
        stat.cursor_after = account.sync_cursor


def enqueue_sync(session: Session, user_id: int, trigger: str, mail_account_id: int | None = None) -> JobRun:
    """Queue a sync job (picked up by the worker). Reuses an already-queued job for the same target."""
    existing = session.scalar(select(JobRun).where(
        JobRun.job_type == "sync", JobRun.status == "queued", JobRun.user_id == user_id,
        JobRun.mail_account_id.is_(None) if mail_account_id is None else JobRun.mail_account_id == mail_account_id,
    ))
    if existing:
        return existing
    job = JobRun(job_type="sync", trigger=trigger, user_id=user_id, mail_account_id=mail_account_id, status="queued")
    session.add(job)
    session.commit()
    return job
