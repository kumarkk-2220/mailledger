"""On-demand statement import: preview -> (user reviews) -> commit -> optional undo.

Nothing here runs on the 30-minute schedule; every step is triggered from the UI.

De-duplication / upsert, in order:
  1. Same statement line imported before (exact fingerprint: account + date + amount + balance/narration + nth
     occurrence)                                                  -> "duplicate", nothing written.
  2. A transaction already in MailLedger for the same payment (same amount and direction, date within
     `statements.match_window_days`, compatible card/account and bank, UPI reference when both have one)
        - created from an email alert                             -> "matched": the alert's row is enriched
                                                                     (reference, balance, account) and marked
                                                                     statement-verified - no second row.
        - created/verified by an earlier statement (same date)    -> "duplicate".
  3. Otherwise                                                    -> "new": inserted (date only), categorised by
                                                                     the normal rules/history/embeddings/LLM chain.
Rows are paired one-to-one (best score first), so two identical ₹10 payments on one day stay two payments.
Later email alerts for a statement-created row merge into it (see sync/ingest.py) instead of duplicating.
"""
from __future__ import annotations

import hashlib
import re
import time as _time
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app.categorization.pipeline import Categorizer
from app.core.config import Settings
from app.db.models import (
    Instrument, JobRun, MerchantAlias, StatementImport, StatementRow, Transaction, User, utcnow,
)
from app.parsing.common import normalize_merchant
from app.parsing.ownership import name_matches
from app.statements.narration import analyze
from app.statements.parse import parse_document
from app.statements.readers import read_document
from app.statements.spec import load_spec, norm
from app.statements.types import StatementError

_BANK_NOISE = {"bank", "ltd", "limited", "of", "the", "co", "corporation", "small", "finance"}
_REVERSAL = re.compile(r"\b(REV|REVERSAL|REVERSED|REFUND|REFUNDED|CHARGEBACK)\b", re.I)


def bank_key(name: str | None) -> str:
    toks = [t for t in norm(name).split() if t not in _BANK_NOISE]
    return toks[0] if toks else norm(name).replace(" ", "")


def _ref_key(ref: str | None) -> str | None:
    if not ref:
        return None
    k = re.sub(r"\W", "", ref).lstrip("0").upper()
    return k if len(k) >= 6 else None


def _tz(name: str):
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return timezone.utc


class StatementService:
    def __init__(self, session: Session, user: User, settings: Settings):
        self.s, self.user, self.st = session, user, settings
        self.cfg = settings.statements
        self.tz = _tz(settings.app.timezone)
        self.spec = load_spec(settings.path(self.cfg.formats_file))
        self._app_names: set[str] | None = None

    # ================================================================== preview
    def preview(self, file_name: str, data: bytes, password: str | None) -> StatementImport:
        if not self.cfg.enabled:
            raise StatementError("disabled", "Statement import is turned off on this server.")
        self.purge_expired()
        if not data:
            raise StatementError("unsupported", "The file is empty.")
        if len(data) > self.cfg.max_file_mb * 1024 * 1024:
            raise StatementError("too_large", f"The file is larger than {self.cfg.max_file_mb} MB.")
        doc = read_document(data, file_name, password, self.cfg.max_pages)
        parsed = parse_document(doc, self.spec)
        if not parsed.entries:
            raise StatementError(
                "no_rows",
                "No transactions were found. MailLedger looks for a table with a date column and withdrawal/"
                "deposit (or amount) columns. If your bank uses other column names, add them to "
                "config/statements.yaml.")

        sha = hashlib.sha256(data).hexdigest()
        imp = StatementImport(
            user_id=self.user.id, status="preview", file_name=(file_name or "statement")[:255],
            file_type=doc.file_type, file_sha256=sha, file_size=len(data), was_encrypted=doc.was_encrypted,
            page_count=doc.page_count, engine=parsed.engine, statement_kind=parsed.kind, bank_name=parsed.bank_name,
            last4=parsed.last4, holder_name=parsed.holder_name, period_start=parsed.period_start,
            period_end=parsed.period_end, balance_checked=parsed.balance_checked, balance_ok=parsed.balance_ok,
            warnings=list(parsed.warnings), counts={},
        )
        imp.holder_matches = self._holder_matches(parsed.holder_name)
        if imp.holder_matches is False:
            imp.warnings.insert(0, f"This statement is in the name of '{parsed.holder_name}', which doesn't match "
                                   "your profile name or aliases. Import it only if it is yours.")
        earlier = self.s.scalar(select(StatementImport).where(
            StatementImport.user_id == self.user.id, StatementImport.file_sha256 == sha,
            StatementImport.status == "imported").order_by(StatementImport.id.desc()).limit(1))
        if earlier is not None:
            imp.warnings.insert(0, f"You imported this exact file on {earlier.imported_at:%d %b %Y}. "
                                   "Rows already in MailLedger are marked 'Already imported'.")
        imp.instrument_id = self._existing_instrument(imp)
        self.s.add(imp)
        self.s.flush()
        for i, e in enumerate(parsed.entries):
            imp.rows.append(StatementRow(
                user_id=self.user.id, row_index=i, page=e.page, txn_date=e.txn_date, value_date=e.value_date,
                description=e.description, reference_no=(e.reference_no or None) and e.reference_no[:64],
                direction=e.direction or "debit", amount=e.amount, balance=e.balance,
                instrument_type=e.instrument_type, card_last4=e.card_last4,
                merchant_raw=e.merchant_raw and e.merchant_raw[:255], upi_vpa=e.upi_vpa and e.upi_vpa[:255],
                fingerprint="", issues=list(e.issues), include=True, status="new",
            ))
        self.rematch(imp)
        return imp

    def update_context(self, imp: StatementImport, bank_name: str | None, kind: str | None, last4: str | None,
                       instrument_id: int | None) -> StatementImport:
        """The user corrects which account/card the statement belongs to -> re-derive and re-match."""
        self._require(imp, "preview")
        if instrument_id:
            inst = self.s.get(Instrument, instrument_id)
            if inst is None or inst.user_id != self.user.id:
                raise StatementError("bad_instrument", "Unknown card/account.")
            imp.instrument_id = inst.id
            imp.bank_name, imp.last4 = inst.bank_name, inst.last4 or None
            imp.statement_kind = "credit_card" if inst.instrument_type == "CREDIT_CARD" else "account"
        else:
            if bank_name is not None:
                imp.bank_name = bank_name.strip() or None
            if kind in ("account", "credit_card"):
                imp.statement_kind = kind
            if last4 is not None:
                imp.last4 = last4.strip() or None
            imp.instrument_id = self._existing_instrument(imp)
        for r in imp.rows:  # payment type / counterparty depend on account vs card
            nar = analyze(r.description, imp.statement_kind, self.spec)
            r.instrument_type, r.merchant_raw = nar.instrument_type, nar.merchant and nar.merchant[:255]
            r.upi_vpa, r.card_last4 = nar.vpa, nar.card_last4
        self.rematch(imp)
        return imp

    def rematch(self, imp: StatementImport) -> None:
        self._fingerprints(imp)
        self._match(imp)
        c = Counter(r.status for r in imp.rows)
        imp.counts = {"rows": len(imp.rows), "new": c["new"], "matched": c["matched"], "duplicate": c["duplicate"],
                      "flagged": sum(1 for r in imp.rows if r.issues),
                      "debits": float(sum(r.amount for r in imp.rows if r.direction == "debit")),
                      "credits": float(sum(r.amount for r in imp.rows if r.direction == "credit"))}
        self.s.flush()

    # ================================================================== commit / undo / discard
    def commit(self, imp: StatementImport, exclude_row_ids: set[int]) -> dict:
        self._require(imp, "preview")
        started = utcnow()
        t0 = _time.monotonic()
        for r in imp.rows:
            r.include = r.id not in exclude_row_ids
        self.rematch(imp)  # mail may have synced since the preview - match against the current ledger
        categorizer = Categorizer(self.s, self.user, self.st)
        aliases = [(a.pattern, a.canonical_name) for a in
                   self.s.scalars(select(MerchantAlias).where(MerchantAlias.user_id == self.user.id))]
        inst = self._instrument(imp)
        n = Counter()
        for r in imp.rows:
            if not r.include:
                r.action = "skipped"
            elif r.status == "duplicate":
                r.action, r.transaction_id = "duplicate", r.match_transaction_id
            elif r.status == "matched":
                t = self.s.get(Transaction, r.match_transaction_id)
                self._enrich(t, r, imp, inst, aliases)
                r.action, r.transaction_id = "merged", t.id
            else:
                key = f"stmt:{r.fingerprint}"
                clash = self.s.scalar(select(Transaction).where(Transaction.user_id == self.user.id,
                                                                Transaction.dedupe_key == key))
                if clash is not None:
                    r.action, r.transaction_id = "duplicate", clash.id
                else:
                    t = self._create(r, imp, inst, aliases)
                    self.s.add(t)
                    self.s.flush()
                    categorizer.apply(t)
                    r.action, r.transaction_id = "created", t.id
            n[r.action] += 1
        result = {"created": n["created"], "merged": n["merged"], "duplicate": n["duplicate"],
                  "skipped": n["skipped"]}
        imp.status, imp.imported_at = "imported", utcnow()
        imp.counts = {**imp.counts, **result}
        self.s.add(JobRun(
            job_type="statement", trigger="manual", user_id=self.user.id, status="success", requested_at=started,
            started_at=started, finished_at=utcnow(), duration_ms=int((_time.monotonic() - t0) * 1000),
            summary={"statement_import_id": imp.id, "file": imp.file_name, "rows": len(imp.rows), **result},
        ))
        self.user.data_version = (self.user.data_version or 0) + 1
        self.s.flush()
        return result

    def undo(self, imp: StatementImport) -> dict:
        """Remove what this import added; alerts it merged into stay, minus the statement link."""
        self._require(imp, "imported")
        removed = unlinked = 0
        for r in imp.rows:
            tid, r.transaction_id = r.transaction_id, None
            t = self.s.get(Transaction, tid) if tid else None
            if t is None:
                continue
            if r.action == "created" and t.statement_import_id == imp.id:
                if t.raw_email_id is None and t.source_count <= 1:
                    self.s.delete(t)
                    removed += 1
                    continue
                # an email alert arrived for it after the import - keep the row as an email transaction
                t.statement_import_id, t.dedupe_key, t.origin = None, None, "email"
            if r.action in ("created", "merged"):
                t.source_count = max(1, t.source_count - 1)
                t.statement_verified = self._linked_elsewhere(t.id, imp.id)
                unlinked += 1
        imp.status, imp.undone_at = "undone", utcnow()
        imp.counts = {**imp.counts, "removed": removed, "unlinked": unlinked}
        self.s.add(JobRun(job_type="statement", trigger="undo", user_id=self.user.id, status="success",
                          started_at=utcnow(), finished_at=utcnow(), duration_ms=0,
                          summary={"statement_import_id": imp.id, "file": imp.file_name, "removed": removed,
                                   "unlinked": unlinked}))
        self.user.data_version = (self.user.data_version or 0) + 1
        self.s.flush()
        return {"removed": removed, "unlinked": unlinked}

    def discard(self, imp: StatementImport) -> None:
        if imp.status == "imported":
            raise StatementError("imported", "Undo the import before deleting it.")
        self.s.delete(imp)
        self.s.flush()

    def purge_expired(self) -> None:
        cutoff = utcnow() - timedelta(hours=self.cfg.preview_ttl_hours)
        self.s.execute(delete(StatementImport).where(
            StatementImport.user_id == self.user.id, StatementImport.status == "preview",
            StatementImport.created_at < cutoff))

    # ================================================================== matching
    def _fingerprints(self, imp: StatementImport) -> None:
        base = f"{bank_key(imp.bank_name)}|{imp.statement_kind}|{imp.last4 or ''}"
        seen: Counter = Counter()
        for r in sorted(imp.rows, key=lambda r: r.row_index):
            disc = str(r.balance) if r.balance is not None else re.sub(r"[^A-Z0-9]", "", r.description.upper())[:80]
            key = f"{base}|{r.txn_date.isoformat()}|{r.direction}|{r.amount}|{disc}"
            seen[key] += 1
            r.fingerprint = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:40]

    def _match(self, imp: StatementImport) -> None:
        rows = sorted(imp.rows, key=lambda r: r.row_index)
        for r in rows:
            r.status, r.match_transaction_id, r.match_reason = "new", None, None
        taken: set[int] = set()

        # 1) the very same statement line was imported before
        prior = self.s.execute(
            select(StatementRow.fingerprint, StatementRow.transaction_id)
            .join(StatementImport, StatementImport.id == StatementRow.import_id)
            .where(StatementRow.user_id == self.user.id, StatementImport.status == "imported",
                   StatementRow.import_id != imp.id, StatementRow.transaction_id.is_not(None),
                   StatementRow.fingerprint.in_([r.fingerprint for r in rows]))
        ).all()
        by_fp: dict[str, list[int]] = defaultdict(list)
        for fp, tid in prior:
            by_fp[fp].append(tid)
        for r in rows:
            free = [t for t in by_fp.get(r.fingerprint, []) if t not in taken]
            if free:
                r.status, r.match_transaction_id = "duplicate", free[0]
                r.match_reason = "Already imported from an earlier statement"
                taken.add(free[0])

        # 2) the same payment is already in the ledger (email alert or an overlapping statement)
        pending = [r for r in rows if r.status == "new"]
        if not pending:
            return
        w = self.cfg.match_window_days
        lo = datetime.combine(min(r.txn_date for r in pending) - timedelta(days=w + 1), time.min, self.tz)
        hi = datetime.combine(max(r.txn_date for r in pending) + timedelta(days=w + 2), time.min, self.tz)
        by_key: dict[tuple, list[Transaction]] = defaultdict(list)
        for t in self.s.scalars(select(Transaction).where(
                Transaction.user_id == self.user.id, Transaction.txn_datetime >= lo, Transaction.txn_datetime < hi)):
            if t.id not in taken:
                by_key[(t.amount, t.direction)].append(t)
        pairs = []
        for r in pending:
            for t in by_key.get((r.amount, r.direction), []):
                scored = self._score(r, t, imp, w)
                if scored:
                    pairs.append((scored[0], r.row_index, t.id, r, t, scored[1]))
        pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
        used_rows: set[int] = set()
        for _, idx, tid, r, t, why in pairs:
            if idx in used_rows or tid in taken:
                continue
            used_rows.add(idx)
            taken.add(tid)
            r.match_transaction_id = tid
            if t.statement_verified:
                r.status, r.match_reason = "duplicate", "Already imported from an earlier statement"
            else:
                r.status, r.match_reason = "matched", why

    def _score(self, r: StatementRow, t: Transaction, imp: StatementImport, window: int) -> tuple[int, str] | None:
        tdate = t.txn_datetime.astimezone(self.tz).date()
        diff = min(abs((tdate - d).days) for d in (r.txn_date, r.value_date) if d is not None)
        if diff > window:
            return None
        if t.statement_verified or t.origin == "statement":
            # statement lines carry exact dates and balances
            if diff != 0 or (r.balance is not None and t.balance_after is not None and r.balance != t.balance_after):
                return None
        last4 = imp.last4
        if imp.statement_kind == "credit_card":
            if t.instrument_type in ("DEBIT_CARD", "NETBANKING", "WALLET") or (t.account_last4 and not t.card_last4):
                return None
            if last4 and t.card_last4 and t.card_last4 != last4:
                return None
        else:
            if t.instrument_type == "CREDIT_CARD":
                return None
            if last4 and t.account_last4 and t.account_last4 != last4:
                return None
            if r.card_last4 and t.card_last4 and r.card_last4 != t.card_last4:
                return None
        if not self._banks_compatible(imp.bank_name, t.bank_name):
            return None
        rref, tref = _ref_key(r.reference_no), _ref_key(t.reference_no)
        ref_hit = bool(tref) and (tref == rref or re.search(rf"(?<![0-9A-Z])0*{re.escape(tref)}(?![0-9A-Z])",
                                                             r.description.upper()) is not None)
        if not ref_hit and rref and tref and rref.isdigit() and tref.isdigit() and len(rref) == len(tref) == 12:
            return None  # two different UPI references -> two different payments
        score = 60 - 12 * diff
        same4 = bool(last4 and last4 in (t.card_last4, t.account_last4)) or bool(
            r.card_last4 and r.card_last4 == t.card_last4)
        first = (t.merchant_normalized or "").split()
        merchant_hit = bool(t.upi_vpa and t.upi_vpa.lower() in r.description.lower()) or bool(
            first and len(first[0]) >= 4 and first[0] in r.description.upper())
        score += 100 * ref_hit + 15 * same4 + 10 * merchant_hit
        if ref_hit:
            why = "Same reference number"
        else:
            why = "Same amount and date" if diff == 0 else f"Same amount, {diff} day{'s' if diff > 1 else ''} apart"
            if merchant_hit:
                why += ", same merchant"
            elif same4:
                why += ", same card/account"
        return score, why

    def _banks_compatible(self, a: str | None, b: str | None) -> bool:
        if not a or not b or b in self.app_names:
            return True
        return bank_key(a) == bank_key(b)

    @property
    def app_names(self) -> set[str]:
        """UPI apps / wallets: their alerts don't say which bank account paid, so they match any bank."""
        if self._app_names is None:
            try:
                data = yaml.safe_load(self.st.path(self.st.filters.senders_file).read_text(encoding="utf-8")) or {}
            except OSError:
                data = {}
            self._app_names = {s.get("bank") for s in data.get("senders", [])
                               if s.get("kind") in ("upi_app", "wallet") and s.get("bank")}
        return self._app_names

    def _linked_elsewhere(self, txn_id: int, import_id: int) -> bool:
        return bool(self.s.scalar(select(exists().where(
            StatementRow.transaction_id == txn_id, StatementRow.import_id != import_id,
            StatementRow.import_id == StatementImport.id, StatementImport.status == "imported"))))

    # ================================================================== writes
    def _enrich(self, t: Transaction, r: StatementRow, imp: StatementImport, inst: Instrument | None,
                aliases: list[tuple[str, str]]) -> None:
        if not t.reference_no and r.reference_no:
            t.reference_no = r.reference_no
        if imp.statement_kind == "account":
            if t.balance_after is None and r.balance is not None:
                t.balance_after = r.balance
            if not t.account_last4 and imp.last4:
                t.account_last4 = imp.last4
        elif not t.card_last4 and imp.last4:
            t.card_last4 = imp.last4
        if not t.bank_name and imp.bank_name:
            t.bank_name = imp.bank_name
        if t.instrument_id is None and inst is not None:
            t.instrument_id = inst.id
        if not t.upi_vpa and r.upi_vpa:
            t.upi_vpa = r.upi_vpa
        if not t.merchant_raw and r.merchant_raw:
            t.merchant_raw = r.merchant_raw
            t.merchant_normalized = t.merchant_normalized or normalize_merchant(r.merchant_raw, t.upi_vpa, aliases)
        t.statement_verified = True
        t.source_count += 1

    def _create(self, r: StatementRow, imp: StatementImport, inst: Instrument | None,
                aliases: list[tuple[str, str]]) -> Transaction:
        account = imp.statement_kind == "account"
        is_rev = r.direction == "credit" and bool(_REVERSAL.search(r.description))
        t = Transaction(
            user_id=self.user.id, instrument_id=inst.id if inst else None,
            txn_datetime=datetime.combine(r.txn_date, time(12, 0), self.tz),  # statements have no time of day
            direction=r.direction, amount=r.amount, currency=self.st.app.currency,
            instrument_type=r.instrument_type, bank_name=imp.bank_name,
            account_last4=imp.last4 if account else None, card_last4=r.card_last4 if account else imp.last4,
            upi_vpa=r.upi_vpa, reference_no=r.reference_no, merchant_raw=r.merchant_raw,
            merchant_normalized=normalize_merchant(r.merchant_raw, r.upi_vpa, aliases),
            balance_after=r.balance if account else None, email_description=r.description,
            ownership_status="verified", parser_name=f"statement:{imp.engine}",
            parser_confidence=0.7 if r.issues else 0.95, dedupe_key=f"stmt:{r.fingerprint}", is_reversal=is_rev,
            origin="statement", time_known=False, statement_verified=True, statement_import_id=imp.id,
        )
        if is_rev and r.reference_no:
            t.reversal_of_id = self.s.scalar(select(Transaction.id).where(
                Transaction.user_id == self.user.id, Transaction.reference_no == r.reference_no,
                Transaction.direction == "debit").limit(1))
        return t

    def _existing_instrument(self, imp: StatementImport) -> int | None:
        if not imp.last4:
            return None
        itype = "CREDIT_CARD" if imp.statement_kind == "credit_card" else "BANK_ACCOUNT"
        for inst in self.s.scalars(select(Instrument).where(
                Instrument.user_id == self.user.id, Instrument.instrument_type == itype,
                Instrument.last4 == imp.last4)):
            if self._banks_compatible(imp.bank_name, inst.bank_name) or inst.bank_name == "Unknown":
                return inst.id
        return None

    def _instrument(self, imp: StatementImport) -> Instrument | None:
        if imp.instrument_id:
            inst = self.s.get(Instrument, imp.instrument_id)
        elif imp.last4:
            itype = "CREDIT_CARD" if imp.statement_kind == "credit_card" else "BANK_ACCOUNT"
            inst = Instrument(user_id=self.user.id, bank_name=imp.bank_name or "Unknown", instrument_type=itype,
                              last4=imp.last4)
            self.s.add(inst)
            self.s.flush()
            imp.instrument_id = inst.id
        else:
            return None
        if inst is not None and not inst.owner_verified:
            inst.owner_verified = True  # the user uploaded this statement as their own
        return inst

    def _holder_matches(self, holder: str | None) -> bool | None:
        if not holder or not self.user.full_name:
            return None
        return name_matches(holder, [self.user.full_name, *(self.user.name_aliases or [])], self.st.ownership)

    @staticmethod
    def _require(imp: StatementImport, status: str) -> None:
        if imp.status != status:
            msg = {"preview": "This statement has already been imported.",
                   "imported": "Only an imported statement can be undone."}[status]
            raise StatementError("wrong_state", msg)
