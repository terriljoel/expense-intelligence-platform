"""OCR discount sign and merge (spec dashboard-and-products D5, D6)."""

from decimal import Decimal

import pytest

from app.integrations.azure.document_intelligence import AzureReceiptOcrProvider
from app.services.ocr import OcrLineItem
from app.services.ocr_discounts import amount_text_is_negative, merge_discounts


def line(
    description: str,
    total: str,
    quantity: str | None = None,
    unit_price: str | None = None,
) -> OcrLineItem:
    return OcrLineItem(
        description=description,
        quantity=Decimal(quantity) if quantity is not None else None,
        unit_price=Decimal(unit_price) if unit_price is not None else None,
        line_total=Decimal(total),
    )


@pytest.mark.parametrize(
    ("text", "negative"),
    [
        ("0,50-", True),
        ("0,50 -", True),
        ("-0,50", True),
        ("- 0,50 €", True),
        ("0,50- A", True),
        ("−0,50", True),
        ("0,50", False),
        ("1,99 A", False),
        ("", False),
        (None, False),
    ],
)
def test_minus_printed_before_or_after_the_amount(
    text: str | None, negative: bool
) -> None:
    assert amount_text_is_negative(text) is negative


def test_discount_is_merged_into_the_product_above() -> None:
    merged = merge_discounts(
        (
            line("Butter", "2.49", "1", "2.49"),
            line("Preisvorteil", "-0.50"),
            line("Milch", "1.98", "2", "0.99"),
            line("Rabatt 20%", "0.40"),  # D5: the word makes it negative
        )
    )

    assert merged == (
        line("Butter", "1.99", "1", "1.99"),
        line("Milch", "1.58", "2", "0.79"),
    )


def test_two_discounts_on_one_product() -> None:
    merged = merge_discounts(
        (
            line("Kaffee", "8.99", None, "8.99"),
            line("Coupon", "-1.00"),
            line("Nachlass", "-0.99"),
        )
    )

    assert merged == (line("Kaffee", "7.00", None, "7.00"),)


def test_discounts_that_cannot_be_merged_stay_separate() -> None:
    items = (
        line("Gutschein", "-5.00"),  # nothing above
        line("Brot", "1.20"),
        line("Discount", "-3.00"),  # larger than the item
        line("Pfandrückgabe", "-0.75", "-3", "0.25"),  # negative after a discount
    )

    assert merge_discounts(items) == items


def test_merged_lines_keep_the_receipt_sum() -> None:
    items = (
        line("Käse", "3.33", "3", "1.11"),
        line("Rabatt", "-0.10"),
        line("Wasser", "0.59"),
    )

    merged = merge_discounts(items)

    assert sum(i.line_total for i in merged) == sum(i.line_total for i in items)
    assert merged[0].unit_price == Decimal("1.08")


def test_azure_trailing_minus_makes_the_line_negative() -> None:
    def item(description: str, amount: float, content: str) -> dict[str, object]:
        return {
            "valueObject": {
                "Description": {"valueString": description},
                "TotalPrice": {
                    "valueCurrency": {"amount": amount, "currencyCode": "EUR"},
                    "content": content,
                },
            }
        }

    fields = {
        "Items": {
            "valueArray": [
                item("Butter", 2.49, "2,49 A"),
                item("Aktion", 0.5, "0,50-"),
            ]
        }
    }

    items = AzureReceiptOcrProvider._line_items(fields)

    assert [i.line_total for i in items] == [Decimal("2.49"), Decimal("-0.50")]
