"""Product scope: only product lines outside bill categories (spec D3)."""

from datetime import date
from decimal import Decimal

from app.models import Receipt, ReceiptItem
from tests.households import IsolatedHousehold


def _receipt(
    household: IsolatedHousehold, category: str, lines: list[tuple[str, str, str]]
) -> None:
    session = household.session
    receipt = Receipt(
        household_id=household.household_id,
        created_by_user_id=household.user_id,
        purchase_date=date(2026, 11, 10),
        stated_total=sum((Decimal(total) for _, _, total in lines), Decimal(0)),
        category=category,
        status="approved",
        approved_at=date(2026, 11, 10),
    )
    session.add(receipt)
    session.flush()
    for position, (line_type, description, total) in enumerate(lines, start=1):
        session.add(
            ReceiptItem(
                household_id=household.household_id,
                receipt_id=receipt.id,
                position=position,
                line_type=line_type,
                description=description,
                normalized_description=description.lower(),
                line_total=Decimal(total),
            )
        )
    session.flush()


def _seed(household: IsolatedHousehold) -> None:
    _receipt(
        household,
        "groceries",
        [
            ("product", "Milk", "1.20"),
            ("discount", "Rabatt", "-0.20"),
            ("fee", "Bag", "0.10"),
        ],
    )
    _receipt(household, "other", [("product", "Bread", "2.50")])
    _receipt(household, "rent", [("product", "Rent", "800.00")])
    _receipt(household, "utilities", [("product", "Electricity", "60.00")])


def test_dashboard_top_items_are_products_only(
    isolated_household: IsolatedHousehold,
) -> None:
    _seed(isolated_household)

    response = isolated_household.client.get("/dashboard?year=2026&month=11")

    assert response.status_code == 200, response.text
    names = {item["description"] for item in response.json()["top_products"]}
    assert names == {"milk", "bread"}


def test_product_insights_skip_bills(isolated_household: IsolatedHousehold) -> None:
    _seed(isolated_household)

    response = isolated_household.client.get("/product-insights")

    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["description"] for item in body["items"]} == {"Milk", "Bread"}
    assert body["counts"]["total"] == 2
