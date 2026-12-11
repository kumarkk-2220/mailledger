"""Value parsers shared by template, generic and LLM extractors."""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from dateutil import parser as dateparser

_NETWORKS = {
    "visa": "Visa",
    "mastercard": "Mastercard",
    "master card": "Mastercard",
    "rupay": "RuPay",
    "amex": "Amex",
    "american express": "Amex",
    "diners": "Diners",
}


def parse_amount(value: str | None) -> Decimal | None:
    if not value:
        return None
    cleaned = re.sub(r"[^\d.]", "", value.replace(",", ""))
    if cleaned.count(".") > 1:
        cleaned = cleaned.rstrip(".")
    try:
        amt = Decimal(cleaned)
    except InvalidOperation:
        return None
    return amt.quantize(Decimal("0.01")) if amt > 0 else None


def parse_txn_datetime(
    date_str: str | None,
    time_str: str | None,
    received_at: datetime,
    tz_name: str,
    dayfirst: bool = True,
) -> datetime:
    """Combine extracted date/time (local to the user) into an aware datetime; fall back to receipt time.

    Sanity rule: a parsed date later than receipt (+1 day) or >400 days earlier is rejected.
    """
    tz = _tz(tz_name)
    received_local = received_at.astimezone(tz)
    if not date_str:
        return received_at
    ds = re.sub(r"(\d)([A-Za-z])", r"\1 \2", date_str)
    ds = re.sub(r"([A-Za-z])(\d)", r"\1 \2", ds).replace(",", " ")
    try:
        d = dateparser.parse(ds, dayfirst=dayfirst, default=datetime(received_local.year, 1, 1))
    except (ValueError, OverflowError):
        return received_at
    if d is None:
        return received_at
    t: time | None = None
    if time_str:
        try:
            t = dateparser.parse(time_str).time()
        except (ValueError, OverflowError):
            t = None
    if t is None:
        # same day as the email -> use receipt time; else noon local
        t = received_local.time() if d.date() == received_local.date() else time(12, 0)
    local = datetime.combine(d.date(), t).replace(tzinfo=tz)
    if local > received_at + timedelta(days=1) or local < received_at - timedelta(days=400):
        return received_at
    return local


def _tz(name: str):
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def detect_network(text: str) -> str | None:
    low = text.lower()
    for key, value in _NETWORKS.items():
        if re.search(rf"\b{re.escape(key)}\b", low):
            return value
    return None


_MERCHANT_NOISE = [
    r"^(upi|neft|imps|rtgs)\s*[-/]?\s*(to|from)\s+",
    r"^(upi|pos|ecom|imps|neft|rtgs|nach|ach|bil|bbps|vps|vin|mmt|pci)[\s/\-:*]+",
    r"\b(pvt|private)\.?\s*(ltd|limited)\.?\b",
    r"\b(ltd|limited|llp|inc|india)\.?$",
    r"\b(ref|txn|transaction)\s*(no|id)?\.?\s*\d+.*$",
    r"[*#]+\d*",
    r"\s+\d{6,}\b.*$",
    r"\s+(on|at)\s*$",
]


def normalize_merchant(raw: str | None, vpa: str | None = None, aliases: list[tuple[str, str]] | None = None) -> str | None:
    """Canonical merchant key used for history-based categorization."""
    name = (raw or "").strip()
    if not name and vpa:
        name = vpa.split("@", 1)[0]
        name = re.sub(r"\d{4,}", "", name)
        name = re.sub(r"[._\-]+", " ", name)
    if not name:
        return None
    for pattern, canonical in aliases or []:
        if pattern.lower() in name.lower():
            return canonical.upper()
    n = name.upper()
    for rx in _MERCHANT_NOISE:
        n = re.sub(rx, "", n, flags=re.IGNORECASE).strip()
    n = re.sub(r"[^A-Z0-9&.' ]+", " ", n)
    n = re.sub(r"\s+", " ", n).strip(" .'")
    return n[:120] or None


def describe(body: str, anchor: str | None, max_len: int = 500) -> str:
    """Pick the sentence(s) that describe the transaction (the ones containing the amount)."""
    sentences = [
        re.sub(r"\s+", " ", s).strip()
        for s in re.split(r"\n\s*\n|(?<=[.!?])\s+(?=[A-Z₹])|\n(?=[A-Z₹])", body)
        if s and s.strip()
    ]
    sentences = [_SALUTATION_PREFIX.sub("", s) for s in sentences]
    if anchor:
        anchor = re.sub(r"\s+", " ", anchor).strip()
        for i, s in enumerate(sentences):
            if anchor in s:
                chosen = " ".join(sentences[i : i + 2]) if len(s) < 120 else s
                return chosen[:max_len].strip()
    return " ".join(sentences)[:max_len].strip()


_SALUTATION_PREFIX = re.compile(r"^(?:dear|hi|hello)\b[^,\n]{0,60},\s*", re.I)
