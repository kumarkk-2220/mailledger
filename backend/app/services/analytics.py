"""Dashboard aggregations. Grouping happens in SQL in the user's timezone, with fiscal-year-aware quarters/years."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.db.models import Category, Instrument, MailAccount, Transaction

Granularity = Literal["week", "month", "quarter", "year"]
GroupBy = Literal["none", "category", "instrument_type", "bank", "direction"]


@dataclass
class Filters:
    date_from: date | None = None
    date_to: date | None = None
    instrument_types: list[str] = field(default_factory=list)
    instrument_ids: list[int] = field(default_factory=list)
    banks: list[str] = field(default_factory=list)
    category_ids: list[int] = field(default_factory=list)  # -1 = Unassigned
    mail_account_ids: list[int] = field(default_factory=list)
    direction: str | None = None  # debit | credit
    search: str | None = None
    include_transfers: bool = False
    include_excluded: bool = False


def _local_bounds(f: Filters, tz: str) -> tuple[datetime | None, datetime | None]:
    z = ZoneInfo(tz)
    start = datetime.combine(f.date_from, time.min, z) if f.date_from else None
    end = datetime.combine(f.date_to + timedelta(days=1), time.min, z) if f.date_to else None
    return start, end


def apply_filters(q: Select, user_id: int, f: Filters, tz: str, cat_alias=None) -> Select:
    cat = cat_alias if cat_alias is not None else Category
    conds = [Transaction.user_id == user_id]
    start, end = _local_bounds(f, tz)
    if start:
        conds.append(Transaction.txn_datetime >= start)
    if end:
        conds.append(Transaction.txn_datetime < end)
    if f.instrument_types:
        conds.append(Transaction.instrument_type.in_(f.instrument_types))
    if f.instrument_ids:
        conds.append(Transaction.instrument_id.in_(f.instrument_ids))
    if f.banks:
        conds.append(Transaction.bank_name.in_(f.banks))
    if f.category_ids:
        real = [c for c in f.category_ids if c > 0]
        parts = []
        if real:
            parts.append(Transaction.category_id.in_(real))
        if -1 in f.category_ids:
            parts.append(Transaction.category_id.is_(None))
        conds.append(or_(*parts))
    if f.mail_account_ids:
        conds.append(Transaction.mail_account_id.in_(f.mail_account_ids))
    if f.direction in ("debit", "credit"):
        conds.append(Transaction.direction == f.direction)
    if not f.include_excluded:
        conds.append(Transaction.excluded.is_(False))
    if not f.include_transfers:
        conds.append(or_(cat.kind.is_(None), cat.kind != "transfer"))
    if f.search:
        like = f"%{f.search.strip()}%"
        conds.append(or_(
            Transaction.merchant_normalized.ilike(like), Transaction.merchant_raw.ilike(like),
            Transaction.email_description.ilike(like), Transaction.upi_vpa.ilike(like),
            Transaction.user_notes.ilike(like), Transaction.reference_no.ilike(like),
        ))
    return q.outerjoin(cat, cat.id == Transaction.category_id).where(and_(*conds))


def bucket_expr(granularity: Granularity, tz: str, fiscal_start_month: int):
    local = func.timezone(tz, Transaction.txn_datetime)
    if granularity in ("week", "month"):
        return func.date_trunc(granularity, local)
    shift = func.make_interval(0, fiscal_start_month - 1)
    return func.date_trunc(granularity, local - shift) + shift


def period_label(start: datetime | date, granularity: Granularity, fiscal_start_month: int) -> str:
    d = start.date() if isinstance(start, datetime) else start
    if granularity == "week":
        return f"{d:%d %b %Y}"
    if granularity == "month":
        return f"{d:%b %Y}"
    fy_start_year = d.year if d.month >= fiscal_start_month else d.year - 1
    if granularity == "quarter":
        q = ((d.month - fiscal_start_month) % 12) // 3 + 1
        if fiscal_start_month == 1:
            return f"Q{q} {d.year}"
        return f"Q{q} FY{(fy_start_year + 1) % 100:02d}"
    if fiscal_start_month == 1:
        return str(d.year)
    return f"FY {fy_start_year}-{(fy_start_year + 1) % 100:02d}"


def _num(v) -> float:
    return float(v or Decimal(0))


def summary(s: Session, user_id: int, f: Filters, tz: str) -> dict:
    debit = func.sum(case((Transaction.direction == "debit", Transaction.amount), else_=0))
    credit = func.sum(case((Transaction.direction == "credit", Transaction.amount), else_=0))
    q = apply_filters(select(debit, credit, func.count(Transaction.id),
                             func.count(Transaction.id).filter(Transaction.category_id.is_(None)),
                             func.min(Transaction.txn_datetime), func.max(Transaction.txn_datetime)), user_id, f, tz)
    d, c, n, unassigned, first, last = s.execute(q).one()
    return {
        "spent": _num(d), "received": _num(c), "net": _num(c) - _num(d), "count": n,
        "unassigned": unassigned, "first_txn": first, "last_txn": last,
    }


def timeseries(s: Session, user_id: int, f: Filters, tz: str, granularity: Granularity, group_by: GroupBy,
               fiscal_start_month: int) -> dict:
    bucket = bucket_expr(granularity, tz, fiscal_start_month).label("bucket")
    cat = aliased(Category)
    amount = Transaction.amount if group_by == "direction" else case(
        (Transaction.direction == "debit", Transaction.amount), else_=0)
    if group_by == "none":
        q = apply_filters(select(bucket, func.sum(amount), func.count(Transaction.id)), user_id, f, tz, cat)
        rows = [(b, "Total", total, n) for b, total, n in s.execute(q.group_by(bucket).order_by(bucket))]
    else:
        key_col = {
            "category": func.coalesce(cat.name, "Unassigned"),
            "instrument_type": Transaction.instrument_type,
            "bank": func.coalesce(Transaction.bank_name, "Unknown"),
            "direction": Transaction.direction,
        }[group_by].label("key")
        q = apply_filters(select(bucket, key_col, func.sum(amount), func.count(Transaction.id)), user_id, f, tz, cat)
        rows = list(s.execute(q.group_by(bucket, key_col).order_by(bucket)))
    periods: dict[datetime, dict] = {}
    keys: dict[str, float] = {}
    for b, key, total, n in rows:
        p = periods.setdefault(b, {"start": b.date().isoformat(), "label": period_label(b, granularity, fiscal_start_month),
                                   "values": {}, "count": 0})
        p["values"][key] = round(_num(total), 2)
        p["count"] += n
        keys[key] = keys.get(key, 0) + _num(total)
    return {"granularity": granularity, "group_by": group_by,
            "keys": [k for k, _ in sorted(keys.items(), key=lambda kv: -kv[1])],
            "periods": list(periods.values())}


def breakdown(s: Session, user_id: int, f: Filters, tz: str, by: str, limit: int = 12) -> list[dict]:
    cat = aliased(Category)
    total = func.sum(Transaction.amount)
    if by == "category":
        q = select(cat.id, func.coalesce(cat.name, "Unassigned"), cat.color, total, func.count(Transaction.id))
        q = apply_filters(q, user_id, f, tz, cat).group_by(cat.id, cat.name, cat.color)
        return [{"key": k or -1, "label": lbl, "amount": round(_num(a), 2), "count": n, "color": color}
                for k, lbl, color, a, n in s.execute(q.order_by(total.desc()).limit(limit))]
    if by in ("instrument_type", "bank", "merchant"):
        col = {
            "instrument_type": Transaction.instrument_type,
            "bank": func.coalesce(Transaction.bank_name, "Unknown"),
            "merchant": func.coalesce(Transaction.merchant_normalized, Transaction.upi_vpa, "Unknown"),
        }[by]
        q = apply_filters(select(col, total, func.count(Transaction.id)), user_id, f, tz, cat).group_by(col)
        return [{"key": k, "label": k, "amount": round(_num(a), 2), "count": n, "color": None}
                for k, a, n in s.execute(q.order_by(total.desc()).limit(limit))]
    if by == "instrument":
        inst = aliased(Instrument)
        q = select(inst.id, inst.nickname, inst.bank_name, inst.instrument_type, inst.last4,
                   func.sum(Transaction.amount), func.count(Transaction.id))
        q = apply_filters(q, user_id, f, tz, cat).outerjoin(inst, inst.id == Transaction.instrument_id)
        q = q.group_by(inst.id).order_by(func.sum(Transaction.amount).desc()).limit(limit)
        return [{"key": k or -1, "label": instrument_label(nick, bank, kind, last4), "amount": round(_num(a), 2),
                 "count": n, "color": None} for k, nick, bank, kind, last4, a, n in s.execute(q)]
    raise ValueError(f"Unknown breakdown {by}")


_KIND = {"CREDIT_CARD": "Credit card", "DEBIT_CARD": "Debit card", "BANK_ACCOUNT": "Account", "UPI": "UPI",
         "WALLET": "Wallet"}


def instrument_label(nickname: str | None, bank: str | None, kind: str | None, last4: str | None) -> str:
    if nickname:
        return nickname
    if not kind:
        return "Not linked to a card/account"
    return f"{bank or 'Unknown'} {_KIND.get(kind, kind.title())} ••{last4}"


def filter_options(s: Session, user_id: int) -> dict:
    banks = [b for (b,) in s.execute(select(Transaction.bank_name).where(
        Transaction.user_id == user_id, Transaction.bank_name.is_not(None)).distinct().order_by(Transaction.bank_name))]
    insts = s.scalars(select(Instrument).where(Instrument.user_id == user_id).order_by(Instrument.bank_name)).all()
    cats = s.scalars(select(Category).where(Category.user_id == user_id).order_by(Category.name)).all()
    accts = s.scalars(select(MailAccount).where(MailAccount.user_id == user_id)).all()
    return {
        "banks": banks,
        "instruments": [{"id": i.id, "label": instrument_label(i.nickname, i.bank_name, i.instrument_type, i.last4),
                         "type": i.instrument_type} for i in insts],
        "categories": [{"id": c.id, "name": c.name, "color": c.color, "kind": c.kind} for c in cats],
        "mail_accounts": [{"id": a.id, "label": a.label or a.email_address, "provider": a.provider} for a in accts],
        "instrument_types": ["CREDIT_CARD", "DEBIT_CARD", "UPI", "NETBANKING", "WALLET", "OTHER"],
    }
