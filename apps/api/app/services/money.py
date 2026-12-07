from decimal import Decimal

CENT = Decimal("0.01")


def round_money(value: Decimal) -> Decimal:
    """Round to cents with the default context rounding (ROUND_HALF_EVEN)."""
    return value.quantize(CENT)
