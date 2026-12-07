"""Discount handling for OCR line items (spec dashboard-and-products D5, D6).

Receipts print a discount as its own line under the product it applies
to, often as "0,50-" or with a word such as "Rabatt". OCR providers
usually return the amount without its sign, so these helpers restore the
sign and fold the discount into the product it belongs to.
"""

import re
from dataclasses import replace
from decimal import Decimal

from app.services.money import round_money
from app.services.ocr import OcrLineItem

DISCOUNT_WORDS = (
    "rabatt",
    "preisvorteil",
    "nachlass",
    "ersparnis",
    "coupon",
    "gutschein",
    "discount",
)
_DISCOUNT_WORD = re.compile(
    r"\b(" + "|".join(DISCOUNT_WORDS) + r")", re.IGNORECASE
)
_MINUS = "-−–"
_SIGNED_AMOUNT = re.compile(
    rf"^\s*[{_MINUS}]\s*\S|\S\s*[{_MINUS}]\s*[A-Za-z]{{0,2}}\s*$"
)


def amount_text_is_negative(text: str | None) -> bool:
    """True if the printed amount carries a leading or trailing minus."""
    return bool(text) and bool(_SIGNED_AMOUNT.search(str(text)))


def is_discount_text(description: str | None) -> bool:
    return bool(description) and bool(_DISCOUNT_WORD.search(str(description)))


def apply_discount_sign(item: OcrLineItem) -> OcrLineItem:
    """Make a line negative when its text names a discount (D5)."""
    if item.line_total > 0 and is_discount_text(item.description):
        return replace(item, line_total=-item.line_total)
    return item


def merge_discounts(items: tuple[OcrLineItem, ...]) -> tuple[OcrLineItem, ...]:
    """Fold each discount line into the product line directly above it (D6).

    A discount with no product above it, or one larger than that
    product's remaining total, stays a separate (negative) line.
    """
    merged: list[OcrLineItem] = []
    for item in map(apply_discount_sign, items):
        previous = merged[-1] if merged else None
        if (
            item.line_total < 0
            and previous is not None
            and previous.line_total > 0
            and -item.line_total <= previous.line_total
        ):
            merged[-1] = _reduce(previous, -item.line_total)
            continue
        merged.append(item)
    return tuple(merged)


def _reduce(product: OcrLineItem, discount: Decimal) -> OcrLineItem:
    total = round_money(product.line_total - discount)
    quantity = abs(product.quantity) if product.quantity is not None else None
    if quantity:
        unit_price: Decimal | None = round_money(total / quantity)
    elif product.unit_price is not None:
        unit_price = round_money(max(product.unit_price - discount, Decimal(0)))
    else:
        unit_price = None
    return replace(product, line_total=total, unit_price=unit_price)
