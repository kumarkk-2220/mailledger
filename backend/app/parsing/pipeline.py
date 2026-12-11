"""Extraction pipeline: ignore rules -> bank template -> generic regex -> (async) LLM fallback."""
from __future__ import annotations

from app.core.config import Settings
from app.parsing.filters import MailFilter
from app.parsing.generic import REVERSAL_WORDS, extract_generic
from app.parsing.template_engine import TemplateEngine
from app.parsing.types import ExtractResult, NormalizedEmail, SenderInfo


class Extractor:
    def __init__(self, settings: Settings, mail_filter: MailFilter | None = None, engine: TemplateEngine | None = None):
        self.settings = settings
        self.filter = mail_filter or MailFilter(settings)
        self.engine = engine or TemplateEngine.load_dir(settings.path(settings.parsing.parsers_dir))

    def extract(self, email: NormalizedEmail, sender: SenderInfo | None, llm_enabled: bool) -> ExtractResult:
        reason = self.filter.should_ignore(email.subject, email.body_text)
        if reason:
            return ExtractResult("ignored", reason=reason)

        tz = self.settings.app.timezone
        dayfirst = self.settings.parsing.date_dayfirst
        txn = self.engine.extract(email, sender, tz, dayfirst)
        if txn is None:
            txn = extract_generic(email, sender, tz, dayfirst)

        if txn is not None and txn.direction == "credit" and REVERSAL_WORDS.search(email.body_text):
            txn.is_reversal = True

        min_conf = self.settings.parsing.min_confidence
        if txn is not None and txn.confidence >= min_conf:
            return ExtractResult("parsed", txn)
        if llm_enabled:
            return ExtractResult("llm_pending", txn, reason="low confidence - queued for LLM extraction")
        if txn is not None and txn.confidence >= 0.4:
            return ExtractResult("parsed", txn, reason="low confidence (LLM disabled)")
        return ExtractResult("needs_review", txn, reason="could not extract a transaction")
