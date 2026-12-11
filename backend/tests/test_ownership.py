from __future__ import annotations

import pytest

from app.core.config import load_settings
from app.parsing.ownership import assess, extract_addressee, match_level

CFG = load_settings(environ={}).ownership
FULL = "Kambaloori Prasanna Kumar"
ALIASES = ["Prasanna"]


@pytest.mark.parametrize(
    "candidate",
    [
        "Prasanna",
        "Prasanna Kumar",
        "Kambaloori Prasanna Kumar",
        "K Prasanna Kumar",
        "Prasanna Kumar K",
        "K.PRASANNA KUMAR",
        "PRASANNA KUMAR KAMBAL",  # truncated by bank
        "Prasana Kumar",  # typo
        "Mr. Prasanna Kumar",
        "PRASANNAKUMAR",
    ],
)
def test_owner_name_variants_match(candidate):
    assert match_level(candidate, [FULL, *ALIASES], CFG) == 2


@pytest.mark.parametrize("candidate", ["Ramesh Kumar", "Lakshmi Devi", "Suresh", "R Prakash"])
def test_other_people_do_not_match(candidate):
    assert match_level(candidate, [FULL, *ALIASES], CFG) == 0


def test_common_token_only_is_weak():
    assert match_level("Kumar", [FULL], CFG) == 1


def test_extract_addressee_variants():
    assert extract_addressee("Dear Prasanna Kumar,\nRs 10 debited", CFG.generic_salutations) == ("Prasanna Kumar", False)
    assert extract_addressee("Dear Customer,\nRs 10 debited", CFG.generic_salutations) == (None, True)
    assert extract_addressee("Hello Mr. K Prasanna Kumar!\nx", CFG.generic_salutations)[0] == "Mr. K Prasanna Kumar"
    name, _ = extract_addressee("Txn alert\nCard Holder Name: PRASANNA KUMAR K\nAmount: Rs 1", CFG.generic_salutations)
    assert name == "PRASANNA KUMAR K"


def test_assess_decisions():
    v = assess("Dear Ramesh Kumar,\nRs 10 debited", None, FULL, ALIASES, False, CFG)
    assert v.status == "not_owner"
    v = assess("Dear Prasanna Kumar K,\nRs 10 debited", None, FULL, ALIASES, False, CFG)
    assert v.status == "verified"
    v = assess("Dear Customer,\nRs 10 debited", None, FULL, ALIASES, owned_last4=True, cfg=CFG)
    assert v.status == "verified"
    v = assess("Dear Customer,\nRs 10 debited", None, FULL, ALIASES, owned_last4=False, cfg=CFG)
    assert v.status == "unverified"
    review_cfg = CFG.model_copy(update={"when_no_name": "review"})
    assert assess("Dear Customer,\nx", None, FULL, ALIASES, False, review_cfg).status == "needs_review"
    # no name configured -> cannot judge
    assert assess("Dear Ramesh,\nx", None, None, [], False, CFG).status == "unverified"
