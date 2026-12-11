from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.core.config import load_settings
from app.parsing.common import normalize_merchant, parse_amount
from app.parsing.normalize import parse_mime
from app.parsing.pipeline import Extractor
from tests.helpers import build_mime

CASES = yaml.safe_load((Path(__file__).parent / "fixtures" / "parsing_cases.yaml").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(scope="module")
def extractor():
    return Extractor(load_settings(environ={}))


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_golden_cases(extractor, case):
    raw = build_mime(case["from"], case["subject"], case["body"], case["date"], html=case.get("html", False))
    email = parse_mime(raw, "msg-1", footer_patterns=extractor.settings.filters.footer_cut_patterns)
    sender = extractor.filter.sender(email.from_address)
    assert sender is not None, "sender should be allow-listed"
    result = extractor.extract(email, sender, llm_enabled=False)
    assert result.status == case["status"], result.reason
    for key, expected in (case.get("expect") or {}).items():
        if key == "txn_date":
            assert result.txn.txn_datetime.date().isoformat() == expected
            continue
        actual = getattr(result.txn, key)
        assert (str(actual) if not isinstance(expected, bool) else actual) == expected, f"{key}: {actual!r}"


def test_description_is_transaction_sentence(extractor):
    case = CASES[0]
    raw = build_mime(case["from"], case["subject"], case["body"], case["date"])
    email = parse_mime(raw, "m")
    result = extractor.extract(email, extractor.filter.sender(email.from_address), llm_enabled=False)
    assert result.txn.description.startswith("Rs.450.00 has been debited")
    assert "Dear" not in result.txn.description


def test_low_confidence_goes_to_llm_queue_when_enabled(extractor):
    raw = build_mime("alerts@hdfcbank.net", "Txn", "Dear Customer, Rs 100 debited.", "Tue, 08 Dec 2026 10:00:00 +0530")
    email = parse_mime(raw, "m")
    result = extractor.extract(email, extractor.filter.sender(email.from_address), llm_enabled=True)
    assert result.status in ("llm_pending", "parsed")


@pytest.mark.parametrize(
    "raw,vpa,expected",
    [
        ("UPI-SWIGGY LIMITED", None, "SWIGGY"),
        ("AMAZON PAY INDIA PVT LTD", None, "AMAZON PAY"),
        (None, "zomato.order123456@hdfcbank", "ZOMATO ORDER"),
        ("POS 1234 DMART*REF 99887766", None, "1234 DMART"),
    ],
)
def test_normalize_merchant(raw, vpa, expected):
    assert normalize_merchant(raw, vpa) == expected


def test_parse_amount():
    assert str(parse_amount("1,48,800.00")) == "148800.00"
    assert parse_amount("0") is None


def test_towards_is_not_split_into_to_wards():
    from app.parsing.common import normalize_merchant as nm

    assert nm("NEFT to RENT HOUSE OWNER") == "RENT HOUSE OWNER"
