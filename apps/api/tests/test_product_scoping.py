"""Household scoping of product links (audit S7, task 10).

``services/product.py`` loads products with ``session.get(Product, id)``
using ids taken from household-scoped receipt items and aliases. That is
safe only because the database refuses links to another household's
product (composite foreign keys on ``(product_id, household_id)``). These
tests pin that guarantee.
"""

from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Product, ProductAlias, ReceiptItem
from tests.households import IsolatedHousehold


def _product(household: IsolatedHousehold, household_id: UUID, name: str) -> Product:
    product = Product(
        household_id=household_id,
        canonical_name=name,
        normalized_name=name.lower(),
    )
    household.session.add(product)
    household.session.flush()
    return product


def _receipt_item(household: IsolatedHousehold) -> ReceiptItem:
    client = household.client
    receipt = client.post(
        "/receipts",
        json={"purchase_date": "2026-07-22", "currency": "EUR", "stated_total": "2.00"},
    )
    assert receipt.status_code == 201, receipt.text
    item = client.post(
        f"/receipts/{receipt.json()['id']}/items",
        json={
            "position": 1,
            "line_type": "product",
            "description": "Scoped Milk",
            "line_total": "2.00",
        },
    )
    assert item.status_code == 201, item.text
    found = household.session.get(ReceiptItem, UUID(item.json()["id"]))
    assert found is not None
    return found


def test_receipt_item_can_only_link_a_product_of_its_household(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    own = _product(isolated_household, isolated_household.household_id, "Own Milk")
    foreign = _product(
        isolated_household, isolated_household.seed.household_id, "Foreign Milk"
    )
    item = _receipt_item(isolated_household)

    with session.begin_nested():
        item.product_id = own.id
        session.flush()  # control: same household is accepted

    with pytest.raises(IntegrityError), session.begin_nested():
        item.product_id = foreign.id
        session.flush()


def test_product_alias_can_only_point_to_a_product_of_its_household(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    own = _product(isolated_household, isolated_household.household_id, "Own Bread")
    foreign = _product(
        isolated_household, isolated_household.seed.household_id, "Foreign Bread"
    )

    def alias(product: Product) -> ProductAlias:
        return ProductAlias(
            household_id=isolated_household.household_id,
            product_id=product.id,
            raw_description="Bread",
            normalized_description="bread",
        )

    with session.begin_nested():
        session.add(alias(own))
        session.flush()  # control: same household is accepted

    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(alias(foreign))
        session.flush()
