"""YAML-driven, per-bank regex templates (config/parsers/*.yaml)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.parsing.common import describe, detect_network, parse_amount, parse_txn_datetime
from app.parsing.types import NormalizedEmail, ParsedTxn, SenderInfo

log = logging.getLogger(__name__)


@dataclass
class Template:
    name: str
    senders: list[str]
    patterns: list[re.Pattern]
    subject: re.Pattern | None = None
    bank: str | None = None
    set: dict = field(default_factory=dict)

    def applies_to(self, email: NormalizedEmail) -> bool:
        addr = email.from_address
        domain = addr.rsplit("@", 1)[-1]
        ok = any(addr == s or domain == s or domain.endswith("." + s) for s in self.senders)
        if ok and self.subject is not None:
            ok = bool(self.subject.search(email.subject or ""))
        return ok


class TemplateEngine:
    def __init__(self, templates: list[Template]):
        self.templates = templates

    @classmethod
    def load_dir(cls, directory: Path) -> TemplateEngine:
        templates: list[Template] = []
        for path in sorted(directory.glob("*.y*ml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for t in data.get("templates", []) or []:
                try:
                    templates.append(
                        Template(
                            name=t["name"],
                            senders=[s.lower() for s in t.get("senders", [])],
                            patterns=[re.compile(p) for p in t.get("patterns", [])],
                            subject=re.compile(t["subject"]) if t.get("subject") else None,
                            bank=t.get("bank"),
                            set=t.get("set", {}) or {},
                        )
                    )
                except (KeyError, re.error) as exc:
                    log.error("Invalid parser template in %s: %s (%s)", path.name, t.get("name"), exc)
        log.info("Loaded %d parser templates from %s", len(templates), directory)
        return cls(templates)

    def extract(self, email: NormalizedEmail, sender: SenderInfo | None, tz: str, dayfirst: bool) -> ParsedTxn | None:
        for tpl in self.templates:
            if not tpl.applies_to(email):
                continue
            for rx in tpl.patterns:
                m = rx.search(email.body_text)
                if not m:
                    continue
                g = {k: (v.strip() if isinstance(v, str) else v) for k, v in m.groupdict().items() if v}
                amount = parse_amount(g.get("amount"))
                if amount is None:
                    continue
                fields = {**g, **tpl.set}
                instrument = fields.get("instrument_type")
                card_kind = (g.get("card_kind") or "").lower()
                if not instrument:
                    instrument = {"credit": "CREDIT_CARD", "debit": "DEBIT_CARD"}.get(card_kind, "OTHER")
                txn = ParsedTxn(
                    amount=amount,
                    direction=fields.get("direction", "debit"),
                    txn_datetime=parse_txn_datetime(g.get("date"), g.get("time"), email.received_at, tz, dayfirst),
                    currency=fields.get("currency", "INR"),
                    instrument_type=instrument,
                    bank_name=tpl.bank or (sender.bank if sender else None),
                    account_last4=g.get("account_last4"),
                    card_last4=g.get("card_last4"),
                    card_network=g.get("card_network") or detect_network(email.body_text),
                    upi_vpa=g.get("vpa"),
                    upi_app=fields.get("upi_app") or (sender.bank if sender and sender.kind == "upi_app" else None),
                    reference_no=g.get("reference_no"),
                    merchant_raw=(g.get("merchant") or "").strip(" .,") or None,
                    balance_after=parse_amount(g.get("balance")),
                    description=describe(email.body_text, m.group(0)[:40]),
                    parser_name=tpl.name,
                    confidence=0.95,
                )
                return txn
        return None
