"""Turn one normalized email into DB rows: raw email -> ownership -> extraction -> dedupe -> categorize."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.categorization.pipeline import Categorizer
from app.core.config import Settings
from app.db.models import Instrument, MailAccount, MerchantAlias, RawEmail, Transaction, User
from app.parsing.common import normalize_merchant
from app.parsing.ownership import assess
from app.parsing.pipeline import Extractor
from app.parsing.types import NormalizedEmail, ParsedTxn, SenderInfo

_FILLABLE = (
    "account_last4", "card_last4", "card_network", "upi_vpa", "upi_app", "reference_no",
    "merchant_raw", "balance_after", "bank_name",
)


class Ingestor:
    def __init__(self, session: Session, user: User, settings: Settings, extractor: Extractor,
                 categorizer: Categorizer | None = None):
        self.s, self.user, self.settings, self.extractor = session, user, settings, extractor
        self.categorizer = categorizer or Categorizer(session, user, settings)
        self.llm_enabled = settings.llm.enabled
        self._aliases: list[tuple[str, str]] | None = None

    @property
    def aliases(self) -> list[tuple[str, str]]:
        if self._aliases is None:
            self._aliases = [
                (a.pattern, a.canonical_name)
                for a in self.s.scalars(select(MerchantAlias).where(MerchantAlias.user_id == self.user.id))
            ]
        return self._aliases

    # ------------------------------------------------------------------ entry
    def ingest(self, account: MailAccount, email: NormalizedEmail, sender: SenderInfo | None) -> str:
        """Returns outcome: created | merged | ignored | not_owner | needs_review | llm_pending."""
        raw = RawEmail(
            user_id=self.user.id,
            mail_account_id=account.id,
            provider_message_id=email.provider_message_id,
            internet_message_id=email.internet_message_id,
            folder=email.folder,
            from_address=email.from_address,
            from_name=email.from_name,
            to_header=email.to_header,
            subject=email.subject,
            received_at=email.received_at,
            body_hash=email.body_hash,
            body_text=email.body_text,
            raw_mime=email.raw_mime,
        )
        self.s.add(raw)
        self.s.flush()

        result = self.extractor.extract(email, sender, self.llm_enabled)
        if result.status == "ignored":
            raw.parse_status, raw.parse_error = "ignored", result.reason
            return "ignored"

        last4 = result.txn.last4 if result.txn else None
        verdict = assess(
            email.body_text, email.to_header, self.user.full_name, self.user.name_aliases or [],
            self._owned_last4(last4), self.settings.ownership,
        )
        raw.addressee_name, raw.ownership_status = verdict.addressee, verdict.status
        if verdict.status == "not_owner":
            raw.parse_status, raw.parse_error = "not_owner", verdict.reason
            return "not_owner"
        if verdict.status == "needs_review":
            raw.parse_status, raw.parse_error = "needs_review", verdict.reason
            return "needs_review"
        if result.status == "llm_pending":
            raw.parse_status, raw.parse_error = "llm_pending", result.reason
            return "llm_pending"
        if result.status == "needs_review" or result.txn is None:
            raw.parse_status, raw.parse_error = "needs_review", result.reason
            return "needs_review"
        return self.record(account, raw, email, result.txn, verdict.status)

    # ------------------------------------------------------------------ persistence
    def record(self, account: MailAccount, raw: RawEmail, email: NormalizedEmail, p: ParsedTxn, ownership: str) -> str:
        existing = self._find_duplicate(p, email.from_address)
        if existing is not None:
            if not existing.time_known:
                # imported from a statement first (date only): the alert supplies the real time + email context
                existing.txn_datetime, existing.time_known = p.txn_datetime, True
                existing.raw_email_id, existing.mail_account_id = raw.id, account.id
                existing.email_subject, existing.email_from = email.subject, email.from_address
                existing.email_body_text, existing.email_received_at = email.body_text, email.received_at
                existing.email_description = p.description or existing.email_description
            for f in _FILLABLE:
                if getattr(existing, f) is None and getattr(p, f, None) is not None:
                    setattr(existing, f, getattr(p, f))
            if existing.ownership_status != "verified" and ownership == "verified":
                existing.ownership_status = "verified"
            existing.source_count += 1
            raw.transaction_id, raw.parse_status = existing.id, "duplicate"
            if not existing.merchant_normalized:
                existing.merchant_normalized = normalize_merchant(existing.merchant_raw, existing.upi_vpa, self.aliases)
            return "merged"

        instrument = self._instrument(p, ownership == "verified")
        t = Transaction(
            user_id=self.user.id,
            mail_account_id=account.id,
            raw_email_id=raw.id,
            instrument_id=instrument.id if instrument else None,
            txn_datetime=p.txn_datetime,
            email_received_at=email.received_at,
            direction=p.direction,
            amount=p.amount,
            currency=p.currency,
            instrument_type=p.instrument_type,
            bank_name=p.bank_name,
            account_last4=p.account_last4,
            card_last4=p.card_last4,
            card_network=p.card_network,
            upi_vpa=p.upi_vpa,
            upi_app=p.upi_app,
            reference_no=p.reference_no,
            merchant_raw=p.merchant_raw,
            merchant_normalized=normalize_merchant(p.merchant_raw, p.upi_vpa, self.aliases),
            balance_after=p.balance_after,
            email_subject=email.subject,
            email_from=email.from_address,
            email_body_text=email.body_text,
            email_description=p.description,
            ownership_status=ownership,
            parser_name=p.parser_name,
            parser_confidence=p.confidence,
            dedupe_key=f"ref:{p.reference_no}:{p.amount}" if p.reference_no else None,
            is_reversal=p.is_reversal,
        )
        if p.is_reversal and p.reference_no:
            original = self.s.scalar(
                select(Transaction.id).where(
                    Transaction.user_id == self.user.id, Transaction.reference_no == p.reference_no,
                    Transaction.direction == "debit",
                )
            )
            t.reversal_of_id = original
        self.s.add(t)
        self.s.flush()
        self.categorizer.apply(t)
        raw.transaction_id, raw.parse_status = t.id, "parsed"
        return "created"

    def _find_duplicate(self, p: ParsedTxn, from_address: str) -> Transaction | None:
        base = [Transaction.user_id == self.user.id, Transaction.amount == p.amount, Transaction.direction == p.direction]
        if p.reference_no:
            hit = self.s.scalar(select(Transaction).where(*base, Transaction.reference_no == p.reference_no))
            if hit:
                return hit
        # same payment reported by a *different* sender (bank + UPI app) within the window
        window = timedelta(minutes=self.settings.parsing.dedupe_window_minutes)
        conds = [
            *base,
            Transaction.txn_datetime.between(p.txn_datetime - window, p.txn_datetime + window),
            Transaction.email_from != from_address,
        ]
        last4 = p.last4
        if last4:
            conds.append(or_(
                and_(Transaction.card_last4.is_(None), Transaction.account_last4.is_(None)),
                Transaction.card_last4 == last4,
                Transaction.account_last4 == last4,
            ))
        if p.reference_no:  # both have refs but they differ -> different payments
            conds.append(or_(Transaction.reference_no.is_(None), Transaction.reference_no == p.reference_no))
        hit = self.s.scalar(select(Transaction).where(*conds).order_by(Transaction.id).limit(1))
        return hit or self._statement_twin(p)

    def _statement_twin(self, p: ParsedTxn) -> Transaction | None:
        """A statement line imported before this alert arrived (date only, no time) for the same payment."""
        try:
            tz = ZoneInfo(self.settings.app.timezone)
        except Exception:  # noqa: BLE001
            tz = timezone.utc
        day = p.txn_datetime.astimezone(tz).date()
        w = self.settings.statements.match_window_days
        lo = datetime.combine(day - timedelta(days=w), time.min, tz)
        hi = datetime.combine(day + timedelta(days=w + 1), time.min, tz)
        conds = [Transaction.user_id == self.user.id, Transaction.amount == p.amount,
                 Transaction.direction == p.direction, Transaction.time_known.is_(False),
                 Transaction.txn_datetime >= lo, Transaction.txn_datetime < hi]
        if p.reference_no:
            conds.append(or_(Transaction.reference_no.is_(None), Transaction.reference_no == p.reference_no))
        last4, card = p.last4, p.instrument_type == "CREDIT_CARD"
        best: tuple[int, Transaction] | None = None
        for t in self.s.scalars(select(Transaction).where(*conds)):
            if card != (t.instrument_type == "CREDIT_CARD"):
                continue
            if last4 and (t.card_last4 or t.account_last4) and last4 not in (t.card_last4, t.account_last4):
                continue  # the alert names a different card/account
            gap = abs((t.txn_datetime.astimezone(tz).date() - day).days)
            if best is None or gap < best[0]:
                best = (gap, t)
        return best[1] if best else None

    def _owned_last4(self, last4: str | None) -> bool:
        if not last4:
            return False
        return bool(self.s.scalar(
            select(func.count()).select_from(Instrument).where(
                Instrument.user_id == self.user.id, Instrument.last4 == last4, Instrument.owner_verified.is_(True)
            )
        ))

    def _instrument(self, p: ParsedTxn, verified: bool) -> Instrument | None:
        if p.card_last4:
            kind, last4 = ("CREDIT_CARD" if p.instrument_type == "CREDIT_CARD" else "DEBIT_CARD"), p.card_last4
        elif p.account_last4:
            kind, last4 = "BANK_ACCOUNT", p.account_last4
        else:
            return None
        bank = p.bank_name or "Unknown"
        inst = self.s.scalar(select(Instrument).where(
            Instrument.user_id == self.user.id, Instrument.bank_name == bank,
            Instrument.instrument_type == kind, Instrument.last4 == last4,
        ))
        if inst is None:
            inst = Instrument(user_id=self.user.id, bank_name=bank, instrument_type=kind, last4=last4,
                              card_network=p.card_network)
            self.s.add(inst)
            self.s.flush()
        if verified and not inst.owner_verified:
            inst.owner_verified = True
        return inst
