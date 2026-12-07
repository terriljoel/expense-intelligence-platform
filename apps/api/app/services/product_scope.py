"""Which receipt lines are product purchases (spec specs/dashboard-and-products D3).

A product is a ``product`` line (never a discount, fee, tax, deposit or
adjustment) on a receipt outside the bill categories. Groceries, shopping,
dining and uncategorised ("other") receipts count. Queries using this must
join ``Receipt``.
"""

from sqlalchemy import ColumnElement, and_

from app.models import Receipt, ReceiptItem

BILL_CATEGORIES = (
    "rent",
    "utilities",
    "health_insurance",
    "university_fees",
    "subscriptions",
    "transport",
    "travel",
)


def is_product_line() -> ColumnElement[bool]:
    """SQL condition: the item is a product purchase."""
    return and_(
        ReceiptItem.line_type == "product",
        Receipt.category.not_in(BILL_CATEGORIES),
    )
