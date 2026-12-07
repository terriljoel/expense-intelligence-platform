"""Money rounding: 0.01 with the default ROUND_HALF_EVEN (audit X6)."""

from decimal import Decimal

import pytest

from app.services.dashboard import _money
from app.services.money import round_money
from app.services.receipt_capture import _parse_money


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.125", "0.12"),
        ("0.135", "0.14"),
        ("-1.005", "-1.00"),
        ("2", "2.00"),
        ("19.999", "20.00"),
    ],
)
def test_round_money_rounds_half_even_to_cents(value: str, expected: str) -> None:
    assert str(round_money(Decimal(value))) == expected


def test_callers_keep_half_even_rounding() -> None:
    assert _parse_money("0,125") == Decimal("0.12")
    assert _parse_money("1.234,565") == Decimal("1234.56")
    assert str(_money(None)) == "0.00"
    assert str(_money(Decimal("0.135"))) == "0.14"
