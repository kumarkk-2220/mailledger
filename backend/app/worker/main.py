"""Background worker: scheduled mailbox syncs, queued (login/manual) syncs, and the LLM queue.

Scheduling state lives in Postgres (mail_accounts.next_sync_at, job_runs), so restarts lose nothing and
several workers can run side by side (SKIP LOCKED job claiming + per-mailbox advisory locks).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import or_, select, update

from app.core.config import for_user, get_settings
from app.core.logging import setup_logging
from app.db.models import JobRun, MailAccount
from app.db.session import SessionLocal
from app.llm.client import LlmClient
from app.sync.orchestrator import SyncService, enqueue_sync
from app.worker.llm_jobs import process_llm_queue

log = logging.getLogger("mailledger.worker")


def schedule_due_syncs() -> int:
    """Queue a sync for every mailbox whose next_sync_at has passed."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        due = s.scalars(select(MailAccount).where(
            MailAccount.enabled.is_(True),
            MailAccount.status != "auth_required",
            or_(MailAccount.next_sync_at.is_(None), MailAccount.next_sync_at <= now),
        )).all()
        settings = get_settings()
        for acc in due:
            interval = for_user(settings, acc.user.settings).sync.interval_minutes
            acc.next_sync_at = now + timedelta(minutes=interval)  # claimed; the sync itself re-sets it
            enqueue_sync(s, acc.user_id, "scheduled", acc.id)
        s.commit()
        return len(due)


def claim_next_job(s) -> JobRun | None:
    q = select(JobRun).where(JobRun.status == "queued", JobRun.job_type == "sync").order_by(JobRun.requested_at).limit(1)
    if s.bind.dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    job = s.scalar(q)
    if job:
        job.status = "running"
        s.commit()
    return job


def run_queued_jobs() -> int:
    ran = 0
    while True:
        with SessionLocal() as s:
            job = claim_next_job(s)
            if job is None:
                return ran
            log.info("Running sync job %s (%s) user=%s mailbox=%s", job.id, job.trigger, job.user_id, job.mail_account_id)
            SyncService(s).run_job(job)
            log.info("Job %s finished: %s %s", job.id, job.status, job.summary)
            ran += 1


def tick() -> None:
    try:
        schedule_due_syncs()
        run_queued_jobs()
    except Exception:  # noqa: BLE001
        log.exception("Sync tick failed")


def llm_tick() -> None:
    try:
        with SessionLocal() as s:
            counts = process_llm_queue(s, get_settings())
            if counts and any(counts.values()):
                log.info("LLM queue: %s", counts)
    except Exception:  # noqa: BLE001
        log.exception("LLM tick failed")


def recover_stale_jobs() -> None:
    with SessionLocal() as s:
        s.execute(update(JobRun).where(JobRun.status == "running").values(
            status="failed", error="worker restarted while job was running", finished_at=datetime.now(timezone.utc)))
        s.commit()


def main() -> None:
    setup_logging()
    settings = get_settings()
    recover_stale_jobs()
    if settings.llm.enabled and settings.hosting.keep_model_loaded:
        threading.Thread(target=lambda: LlmClient(settings.llm).warmup(), daemon=True).start()

    sched = BlockingScheduler(timezone="UTC")
    first = datetime.now(timezone.utc) + timedelta(seconds=5)
    # queued (login/manual) jobs are picked up quickly; due-ness of scheduled syncs is checked each tick
    sched.add_job(tick, "interval", seconds=min(10, settings.sync.scheduler_tick_seconds), next_run_time=first,
                  max_instances=1, coalesce=True, id="sync")
    sched.add_job(llm_tick, "interval", seconds=30, next_run_time=first + timedelta(seconds=20),
                  max_instances=1, coalesce=True, id="llm")
    log.info("Worker started: sync every %s min (per-user overridable), look-back %s days",
             settings.sync.interval_minutes, settings.sync.lookback_days)
    sched.start()


if __name__ == "__main__":
    main()
