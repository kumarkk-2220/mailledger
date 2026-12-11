"""Seed a demo user with ~6 months of synthetic bank/UPI/card alert emails, run through the real pipeline.

    python -m app.tools.demo            # creates demo@example.com / demo-password-123
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from sqlalchemy import select

from app.categorization.pipeline import seed_user_categories
from app.core.config import for_user, get_settings
from app.core.security import encrypt_json, hash_password
from app.db.models import Category, MailAccount, Transaction, User
from app.db.session import SessionLocal
from app.parsing.filters import MailFilter
from app.parsing.normalize import parse_mime
from app.parsing.pipeline import Extractor
from app.services.categories import set_user_category
from app.sync.ingest import Ingestor

EMAIL, PASSWORD = "demo@example.com", "demo-password-123"
NAMES = ["Prasanna Kumar", "K Prasanna Kumar", "Customer", "Prasanna Kumar K"]

UPI = [("swiggy@icici", "SWIGGY", 180, 650), ("zomato@hdfcbank", "ZOMATO", 200, 900), ("blinkit@ybl", "BLINKIT", 150, 1800),
       ("zepto@axl", "ZEPTO", 120, 1400), ("uber@axisbank", "UBER", 90, 600), ("rapido@ybl", "RAPIDO", 40, 200),
       ("bescom@icici", "BESCOM", 900, 2600), ("chaipoint@okhdfc", "CHAI POINT", 60, 240), ("9876501234@ybl", "RAVI", 100, 2000),
       ("apollopharmacy@icici", "APOLLO PHARMACY", 150, 1600), ("irctc@sbi", "IRCTC", 400, 3200)]
CARD = [("AMAZON PAY INDIA", 300, 6000), ("FLIPKART", 400, 8000), ("NETFLIX", 649, 649), ("INDIAN OIL PETROL", 1500, 3500),
        ("MAKEMYTRIP", 3000, 14000), ("DECATHLON SPORTS", 800, 5000), ("BIGBASKET", 700, 3200)]


def _mime(frm: str, subject: str, body: str, when: datetime) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "Prasanna Kumar <me@example.com>", subject
    m["Date"], m["Message-ID"] = format_datetime(when), make_msgid(domain="demo.local")
    m.set_content(body)
    return bytes(m)


def generate(now: datetime, days: int = 190) -> list[bytes]:
    rnd = random.Random(42)
    out: list[bytes] = []
    ref = 640000000000
    for d in range(days, -1, -1):
        day = now - timedelta(days=d)
        for _ in range(rnd.choice([0, 1, 1, 2, 2, 3])):
            when = day.replace(hour=rnd.randint(8, 22), minute=rnd.randint(0, 59), second=0)
            if when > now:
                continue
            ref += rnd.randint(1, 999)
            name = rnd.choice(NAMES)
            if rnd.random() < 0.62:
                vpa, merch, lo, hi = rnd.choice(UPI)
                amt = rnd.randint(lo, hi)
                body = (f"Dear {name},\n\nRs.{amt:,}.00 has been debited from account **1234 to VPA {vpa} {merch} on "
                        f"{when:%d-%m-%y}. Your UPI transaction reference number is {ref}.\n")
                out.append(_mime("alerts@hdfcbank.net", "You have done a UPI txn", body, when))
            else:
                merch, lo, hi = rnd.choice(CARD)
                amt = rnd.randint(lo, hi)
                if rnd.random() < 0.5:
                    body = (f"Dear {name},\nYour ICICI Bank Credit Card XX4321 has been used for a transaction of INR {amt:,}.00 "
                            f"on {when:%b %d, %Y} at {when:%H:%M:%S}. Info: {merch}.\n")
                    out.append(_mime("credit_cards@icicibank.com", "Transaction alert", body, when))
                else:
                    body = (f"Dear {name},\nINR {amt:,}.00 was spent on your Axis Bank Debit Card no. XX5555 on "
                            f"{when:%d-%m-%Y} {when:%H:%M:%S} IST at {merch}. Avl Bal: INR 52,000.00\n")
                    out.append(_mime("alerts@axisbank.com", "Debit Card Transaction Alert", body, when))
        if day.day == 1:  # salary + rent + card bill
            out.append(_mime("alerts@hdfcbank.net", "Account credited",
                             f"Dear Prasanna Kumar,\nRs 1,45,000.00 has been credited to your account XX1234 towards SALARY ACME TECH. Avl Bal Rs 2,10,000.00\n",
                             day.replace(hour=9)))
            out.append(_mime("alerts@hdfcbank.net", "Account debited",
                             f"Dear Prasanna Kumar,\nYour A/c XX1234 has been debited with INR 32,000.00 on {day:%d-%m-%Y} towards NEFT to RENT HOUSE OWNER.\n",
                             day.replace(hour=10)))
        if day.day == 15:
            out.append(_mime("alerts@hdfcbank.net", "Spouse alert",
                             f"Dear Lakshmi Devi,\nRs.2,500.00 has been debited from account **9911 to VPA salon@ybl SALON on {day:%d-%m-%y}. "
                             f"Your UPI transaction reference number is {ref + 7}.\n", day.replace(hour=18)))
    return out


def main() -> None:
    st = get_settings()
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        user = s.scalar(select(User).where(User.email == EMAIL))
        if user:
            s.delete(user)
            s.commit()
        user = User(email=EMAIL, password_hash=hash_password(PASSWORD), display_name="Demo",
                    full_name="Kambaloori Prasanna Kumar", name_aliases=["Prasanna"], settings={}, is_admin=False)
        s.add(user)
        s.flush()
        seed_user_categories(s, user, st)
        acc = MailAccount(user_id=user.id, provider="imap", auth_type="app_password", email_address="me@example.com",
                          label="Demo mailbox (offline)", enabled=False,
                          credentials_enc=encrypt_json({"username": "demo", "password": "demo"}), sync_cursor={},
                          last_synced_at=now)
        s.add(acc)
        s.commit()
        us = for_user(st, user.settings)
        mf = MailFilter(us)
        ing = Ingestor(s, user, us, Extractor(us, mf))
        outcomes: dict[str, int] = {}
        for i, raw in enumerate(generate(now)):
            email = parse_mime(raw, f"demo-{i}", "INBOX", None, us.filters.footer_cut_patterns)
            with s.begin_nested():
                o = ing.ingest(acc, email, mf.sender(email.from_address))
            outcomes[o] = outcomes.get(o, 0) + 1
        s.commit()
        # a few user choices so history-based categorisation has something to learn from
        cats = {c.name: c for c in s.scalars(select(Category).where(Category.user_id == user.id))}
        for merchant, cat in [("CHAI POINT", "Food & Dining"), ("RAVI", "Transfers"), ("RENT HOUSE OWNER", "Rent & Housing")]:
            t = s.scalar(select(Transaction).where(Transaction.user_id == user.id, Transaction.merchant_normalized == merchant).limit(1))
            if t:
                set_user_category(s, user, us, t, cats[cat].id, apply_to_merchant=merchant != "RAVI")
        s.commit()
        print(f"Demo user {EMAIL} / {PASSWORD}: {outcomes}")


if __name__ == "__main__":
    main()
