"""Categorization chain: user rules -> history -> embeddings kNN -> (async) LLM -> Unassigned.

Only *trusted* labels feed history/embeddings: categories the user set themselves or that came from a rule.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.categorization.embeddings import from_bytes, get_embedder, knn_vote, to_bytes
from app.core.config import Settings
from app.db.models import Category, CategoryRule, Transaction, User

TRUSTED_SOURCES = ("rule",)


@dataclass
class Decision:
    category_id: int | None
    source: str  # rule | history | embedding | llm | none
    confidence: float | None
    needs_llm: bool = False


def txn_text(t: Transaction) -> str:
    parts = [t.merchant_normalized or t.merchant_raw or "", t.upi_vpa or "", t.email_description or ""]
    return " | ".join(p for p in parts if p)[:500]


def rule_matches(rule: CategoryRule, t: Transaction) -> bool:
    fields = {
        "merchant": f"{t.merchant_normalized or ''} {t.merchant_raw or ''}",
        "description": t.email_description or "",
        "vpa": t.upi_vpa or "",
        "sender": t.email_from or "",
    }
    hay = " ".join(fields.values()) if rule.field == "any" else fields.get(rule.field, "")
    pat = rule.pattern
    if rule.match_type == "equals":
        return hay.strip().lower() == pat.lower() or (t.merchant_normalized or "").lower() == pat.lower()
    if rule.match_type == "regex":
        try:
            return re.search(pat, hay, re.I) is not None
        except re.error:
            return False
    if rule.match_type == "word":
        return re.search(rf"(?<![a-z0-9]){re.escape(pat.strip())}(?![a-z0-9])", hay, re.I) is not None
    return pat.lower() in hay.lower()


class Categorizer:
    def __init__(self, session: Session, user: User, settings: Settings):
        self.s, self.user, self.cfg = session, user, settings.categorization
        self.llm_enabled = settings.llm.enabled and self.cfg.llm.enabled
        self._rules: list[CategoryRule] | None = None
        self._income: set[int] | None = None
        self._labelled: tuple[np.ndarray, list[int]] | None = None
        self._embed = get_embedder(self.cfg.embeddings.model) if self.cfg.embeddings.enabled else None

    # ------------------------------------------------------------- steps
    @property
    def rules(self) -> list[CategoryRule]:
        if self._rules is None:
            self._rules = list(
                self.s.scalars(
                    select(CategoryRule)
                    .where(CategoryRule.user_id == self.user.id, CategoryRule.enabled.is_(True))
                    .order_by(CategoryRule.priority, CategoryRule.id)
                )
            )
        return self._rules

    @property
    def income_categories(self) -> set[int]:
        if self._income is None:
            self._income = set(self.s.scalars(select(Category.id).where(
                Category.user_id == self.user.id, Category.kind == "income")))
        return self._income

    def by_rule(self, t: Transaction) -> Decision | None:
        for rule in self.rules:
            # starter keyword rules never file money going out under income ("MAID SALARY" is a payment)
            if rule.source == "seed" and t.direction == "debit" and rule.category_id in self.income_categories:
                continue
            if rule_matches(rule, t):
                return Decision(rule.category_id, "rule", 1.0 if rule.source != "seed" else 0.9)
        return None

    def by_history(self, t: Transaction) -> Decision | None:
        if not self.cfg.history.enabled or not (t.merchant_normalized or t.upi_vpa):
            return None
        conds = []
        if t.merchant_normalized:
            conds.append(Transaction.merchant_normalized == t.merchant_normalized)
        if t.upi_vpa:
            conds.append(Transaction.upi_vpa == t.upi_vpa)
        q = (
            select(Transaction.user_category_id, Transaction.auto_category_id, Transaction.auto_category_source)
            .where(
                Transaction.user_id == self.user.id,
                Transaction.id != (t.id or -1),
                or_(*conds),
                or_(Transaction.user_category_id.is_not(None), Transaction.auto_category_source.in_(TRUSTED_SOURCES)),
            )
            .order_by(Transaction.txn_datetime.desc())
            .limit(self.cfg.history.lookback)
        )
        rows = self.s.execute(q).all()
        if not rows:
            return None
        if rows[0].user_category_id:  # the user's most recent explicit choice wins
            return Decision(rows[0].user_category_id, "history", 0.95)
        votes = Counter(r.user_category_id or r.auto_category_id for r in rows)
        cat, n = votes.most_common(1)[0]
        share = n / len(rows)
        if share >= self.cfg.history.min_agreement:
            return Decision(cat, "history", round(share, 2))
        return None

    def _labelled_matrix(self) -> tuple[np.ndarray, list[int]]:
        if self._labelled is None:
            rows = self.s.execute(
                select(Transaction.embedding, Transaction.user_category_id, Transaction.auto_category_id).where(
                    Transaction.user_id == self.user.id,
                    Transaction.embedding.is_not(None),
                    or_(Transaction.user_category_id.is_not(None), Transaction.auto_category_source.in_(TRUSTED_SOURCES)),
                )
            ).all()
            vecs = [from_bytes(r.embedding) for r in rows]
            labels = [r.user_category_id or r.auto_category_id for r in rows]
            self._labelled = (np.vstack(vecs) if vecs else np.zeros((0, 0), dtype=np.float32), labels)
        return self._labelled

    def by_embedding(self, t: Transaction) -> Decision | None:
        if self._embed is None:
            return None
        if t.embedding is None:
            t.embedding = to_bytes(self._embed([txn_text(t)])[0])
        matrix, labels = self._labelled_matrix()
        if matrix.size == 0:
            return None
        cat, sim = knn_vote(from_bytes(t.embedding), matrix, labels, self.cfg.embeddings.k)
        if cat and sim >= self.cfg.embeddings.min_similarity:
            return Decision(cat, "embedding", round(sim, 3))
        return None

    # ------------------------------------------------------------- entry points
    def decide(self, t: Transaction) -> Decision:
        for step in (self.by_rule, self.by_history, self.by_embedding):
            d = step(t)
            if d:
                return d
        return Decision(None, "none", None, needs_llm=self.llm_enabled)

    def apply(self, t: Transaction) -> Decision:
        d = self.decide(t)
        t.set_auto_category(d.category_id, d.source, d.confidence)
        t.needs_llm_category = d.needs_llm and t.user_category_id is None
        if self._embed is not None and t.embedding is None:
            t.embedding = to_bytes(self._embed([txn_text(t)])[0])
        return d

    def invalidate(self) -> None:
        self._rules = None
        self._income = None
        self._labelled = None


# ------------------------------------------------------------------ seeding
def seed_user_categories(session: Session, user: User, settings: Settings) -> None:
    path: Path = settings.path(settings.categorization.categories_file)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    existing = {c.name for c in session.scalars(select(Category).where(Category.user_id == user.id))}
    created: list[tuple[Category, list[str]]] = []
    for c in data.get("categories", []):
        if c["name"] in existing:
            continue
        cat = Category(user_id=user.id, name=c["name"], kind=c.get("kind", "expense"), color=c.get("color"),
                       hints=c.get("hints", []), is_system=True)
        session.add(cat)
        created.append((cat, c.get("hints", [])))
    session.flush()
    if data.get("seed_rules", True):
        for cat, hints in created:
            for h in hints:
                if h.strip():
                    session.add(CategoryRule(user_id=user.id, field="any", match_type="word", pattern=h.strip(),
                                             category_id=cat.id, priority=200 - min(len(h), 50), source="seed"))
    session.flush()
