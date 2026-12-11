"""Decide whether an email belongs to the mailbox owner, using the name it is addressed to.

Handles the many ways Indian banks write a name:
  "Prasanna Kumar", "K Prasanna Kumar", "Prasanna Kumar K", "KAMBALOORI PRASANNA KUMAR",
  "K.PRASANNA KUMAR", truncated "PRASANNA KUMAR KAMBAL", typos "Prasana Kumar".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.core.config import OwnershipCfg
from app.parsing.normalize import to_display_names

_TITLES = {"mr", "mrs", "ms", "miss", "dr", "shri", "sri", "smt", "kum", "master", "prof"}

_SALUTATION = re.compile(
    r"(?im)^\s*(?:dear|hi|hello|greetings)\s*,?\s+((?:(?:mr|mrs|ms|miss|dr|shri|smt)\.?\s+)?[A-Za-z][A-Za-z .'\-]{0,60}?)\s*(?:[,:!\n]|$)"
)
_LABELLED = re.compile(
    r"(?i)(?:card\s*holder(?:'s)?\s*name|customer\s*name|name\s+of\s+(?:the\s+)?(?:card\s*holder|customer|account\s*holder)|account\s*holder(?:\s*name)?)\s*[:\-]\s*([A-Za-z][A-Za-z .'\-]{1,60}?)\s*(?:[,\n]|$)"
)


@dataclass
class OwnershipVerdict:
    status: str  # verified | unverified | not_owner | needs_review
    addressee: str | None
    reason: str


def tokens(name: str) -> list[str]:
    name = re.sub(r"[^a-z ]", " ", name.lower().replace(".", " "))
    return [t for t in name.split() if t and t not in _TITLES]


def extract_addressee(body: str, generic: list[str]) -> tuple[str | None, bool]:
    """Return (name, is_generic). Looks at the first ~40 lines (greeting area) and labelled fields."""
    head = "\n".join(body.splitlines()[:40])
    generic_set = {g.lower() for g in generic}
    for rx in (_SALUTATION, _LABELLED):
        for m in rx.finditer(head if rx is _SALUTATION else body):
            cand = m.group(1).strip(" .,-")
            low = re.sub(r"^(mr|mrs|ms|miss|dr|shri|smt)\.?\s+", "", cand.lower()).strip()
            if not low:
                continue
            if low in generic_set or any(low.startswith(g) for g in generic_set):
                return None, True
            return cand, False
    return None, False


def _similar(a: str, b: str, threshold: float) -> bool:
    if a == b:
        return True
    if len(a) >= 4 and len(b) > len(a) and b.startswith(a):  # truncated by the bank
        return True
    if min(len(a), len(b)) < 4:
        return False
    return SequenceMatcher(None, a, b).ratio() >= threshold


def name_matches(candidate: str, references: list[str], cfg: OwnershipCfg) -> bool:
    return match_level(candidate, references, cfg) == 2


def match_level(candidate: str, references: list[str], cfg: OwnershipCfg) -> int:
    """2 = strong match, 1 = only common tokens/initials matched (e.g. 'Kumar'), 0 = different person."""
    cand = tokens(candidate)
    if not cand:
        return 0
    common = {c.lower() for c in cfg.common_tokens}
    best = 0
    for ref in references:
        ref_tokens = tokens(ref)
        if not ref_tokens:
            continue
        # allow "PRASANNAKUMAR" style concatenations
        expanded = ref_tokens + [a + b for a, b in zip(ref_tokens, ref_tokens[1:])]
        strong_hit = False
        ok = True
        for t in cand:
            if len(t) == 1:  # initial
                if not any(r.startswith(t) for r in ref_tokens):
                    ok = False
                    break
                continue
            hit = next((r for r in expanded if _similar(t, r, cfg.fuzzy_threshold)), None)
            if hit is None:
                ok = False
                break
            if t not in common and hit not in common:
                strong_hit = True
        if ok:
            best = max(best, 2 if strong_hit else 1)
    return best


def assess(
    body: str,
    to_header: str | None,
    full_name: str | None,
    aliases: list[str],
    owned_last4: bool,
    cfg: OwnershipCfg,
) -> OwnershipVerdict:
    if not cfg.enabled:
        return OwnershipVerdict("unverified", None, "ownership check disabled")
    references = [n for n in [full_name, *aliases] if n and n.strip()]
    addressee, generic = extract_addressee(body, cfg.generic_salutations)

    if addressee and references:
        level = match_level(addressee, references, cfg)
        if level == 2:
            return OwnershipVerdict("verified", addressee, "addressee name matches")
        if level == 1:
            if owned_last4:
                return OwnershipVerdict("verified", addressee, "partial name match + owned card/account")
            return OwnershipVerdict("unverified", addressee, f"only a common name part matched ('{addressee}')")
        return OwnershipVerdict("not_owner", addressee, f"addressed to '{addressee}'")

    if owned_last4:
        return OwnershipVerdict("verified", addressee, "card/account belongs to user")

    if references and not generic:
        for display in to_display_names(to_header):
            if name_matches(display, references, cfg):
                return OwnershipVerdict("verified", display, "To: display name matches")

    if not references:
        return OwnershipVerdict("unverified", addressee, "no name configured in profile")

    policy = cfg.when_no_name
    if policy == "reject":
        return OwnershipVerdict("not_owner", addressee, "no addressee name (policy: reject)")
    if policy == "review":
        return OwnershipVerdict("needs_review", addressee, "no addressee name (policy: review)")
    return OwnershipVerdict("unverified", addressee, "no addressee name")
