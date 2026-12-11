from datetime import date

import pytest

from app.services.analytics import period_label


@pytest.mark.parametrize(
    "d,g,fs,expected",
    [
        (date(2026, 4, 1), "quarter", 4, "Q1 FY27"),
        (date(2026, 10, 1), "quarter", 4, "Q3 FY27"),
        (date(2027, 1, 1), "quarter", 4, "Q4 FY27"),
        (date(2026, 4, 1), "year", 4, "FY 2026-27"),
        (date(2026, 10, 1), "quarter", 1, "Q4 2026"),
        (date(2026, 1, 1), "year", 1, "2026"),
        (date(2026, 12, 1), "month", 4, "Dec 2026"),
        (date(2026, 12, 7), "week", 4, "07 Dec 2026"),
    ],
)
def test_period_labels(d, g, fs, expected):
    assert period_label(d, g, fs) == expected
