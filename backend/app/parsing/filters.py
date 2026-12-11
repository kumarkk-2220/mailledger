"""Cheap pre-filters run on headers before any body is downloaded."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from app.core.config import Settings
from app.parsing.types import SenderInfo


@dataclass
class SenderEntry:
    bank: str
    kind: str
    domain: str | None = None
    address: str | None = None


class SenderDirectory:
    def __init__(self, entries: list[SenderEntry], allow_unknown: bool = False):
        self.entries = entries
        self.allow_unknown = allow_unknown

    @classmethod
    def load(cls, path: Path) -> SenderDirectory:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        entries = []
        for e in data.get("senders", []) or []:
            if e.get("enabled", True) is False:
                continue
            entries.append(
                SenderEntry(
                    bank=e.get("bank", "Unknown"),
                    kind=e.get("kind", "bank"),
                    domain=(e.get("domain") or "").lower() or None,
                    address=(e.get("address") or "").lower() or None,
                )
            )
        return cls(entries, bool(data.get("allow_unknown_senders", False)))

    def match(self, from_address: str) -> SenderInfo | None:
        addr = (from_address or "").lower().strip()
        domain = addr.rsplit("@", 1)[-1] if "@" in addr else addr
        for e in self.entries:
            if e.address and addr == e.address:
                return SenderInfo(e.bank, e.kind, e.address)
        for e in self.entries:
            if e.domain and (domain == e.domain or domain.endswith("." + e.domain)):
                return SenderInfo(e.bank, e.kind, e.domain)
        return None

    @property
    def domains(self) -> list[str]:
        return [e.domain for e in self.entries if e.domain]

    @property
    def addresses(self) -> list[str]:
        return [e.address for e in self.entries if e.address]


class MailFilter:
    def __init__(self, settings: Settings):
        f = settings.filters
        self.senders = SenderDirectory.load(settings.path(f.senders_file))
        self.subject_kw = [k.lower() for k in f.subject_keywords]
        self.body_kw = [k.lower() for k in f.body_keywords]
        self.ignore = [re.compile(p) for p in f.ignore_patterns]

    def sender(self, from_address: str) -> SenderInfo | None:
        info = self.senders.match(from_address)
        if info is None and self.senders.allow_unknown:
            return SenderInfo("Unknown", "unknown", "")
        return info

    def header_candidate(self, from_address: str, subject: str) -> bool:
        """Download the body only for allow-listed senders (and keyword subjects if unknown senders allowed)."""
        if self.senders.match(from_address):
            return True
        if self.senders.allow_unknown:
            s = (subject or "").lower()
            return any(k in s for k in self.subject_kw)
        return False

    def should_ignore(self, subject: str, body: str) -> str | None:
        text = f"{subject}\n{body[:1500]}"
        for rx in self.ignore:
            if rx.search(text):
                return f"ignore pattern: {rx.pattern[:60]}"
        lowered = text.lower()
        if self.body_kw and not any(k in lowered for k in self.body_kw):
            return "no transaction keywords"
        return None
