"""User category overrides and the learning that follows them."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.categorization.pipeline import Categorizer
from app.core.config import Settings
from app.db.models import CategoryChange, CategoryRule, Transaction, User


def set_user_category(s: Session, user: User, settings: Settings, txn: Transaction, category_id: int | None,
                      apply_to_merchant: bool) -> int:
    """Store the user's category, audit it and propagate. Returns number of other txns updated."""
    old = txn.category_id
    txn.set_user_category(category_id)
    txn.needs_llm_category = False
    s.add(CategoryChange(user_id=user.id, transaction_id=txn.id, old_category_id=old, new_category_id=category_id,
                         applied_to_merchant=apply_to_merchant))
    s.flush()
    updated = 0
    merchant = txn.merchant_normalized
    if category_id and merchant and apply_to_merchant:
        rule = s.scalar(select(CategoryRule).where(
            CategoryRule.user_id == user.id, CategoryRule.field == "merchant", CategoryRule.match_type == "equals",
            CategoryRule.pattern == merchant))
        if rule:
            rule.category_id, rule.enabled = category_id, True
        else:
            s.add(CategoryRule(user_id=user.id, field="merchant", match_type="equals", pattern=merchant,
                               category_id=category_id, priority=10, source="override"))
        s.flush()
        for other in s.scalars(select(Transaction).where(
                Transaction.user_id == user.id, Transaction.merchant_normalized == merchant,
                Transaction.id != txn.id, Transaction.user_category_id.is_(None))):
            other.set_auto_category(category_id, "rule", 1.0)
            other.needs_llm_category = False
            updated += 1
    elif merchant:
        # learning without a rule: unassigned txns of this merchant now resolve through history
        categorizer = Categorizer(s, user, settings)
        for other in s.scalars(select(Transaction).where(
                Transaction.user_id == user.id, Transaction.merchant_normalized == merchant,
                Transaction.id != txn.id, Transaction.category_id.is_(None))):
            if categorizer.apply(other).category_id:
                updated += 1
    user.data_version = (user.data_version or 0) + 1
    return updated


def recategorize_all(s: Session, user: User, settings: Settings) -> int:
    """Re-run automatic categorization for every txn without a user-chosen category (after rule edits)."""
    categorizer = Categorizer(s, user, settings)
    n = 0
    for t in s.scalars(select(Transaction).where(Transaction.user_id == user.id,
                                                 Transaction.user_category_id.is_(None))
                       .order_by(Transaction.txn_datetime)):
        categorizer.apply(t)
        n += 1
    user.data_version = (user.data_version or 0) + 1
    return n
