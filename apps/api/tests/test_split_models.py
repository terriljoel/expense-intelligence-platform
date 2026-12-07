"""Database guarantees for bill splitting (spec: specs/bill-splitting/spec.md)."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Receipt,
    ReceiptBillSplit,
    ReceiptItem,
    ReceiptItemShare,
    Settlement,
    User,
)
from tests.households import IsolatedHousehold


def _receipt_with_item(
    session: Session, household_id: UUID, user_id: UUID
) -> ReceiptItem:
    receipt = Receipt(
        household_id=household_id,
        created_by_user_id=user_id,
        purchase_date=date(2026, 12, 1),
        stated_total=Decimal("3.00"),
    )
    session.add(receipt)
    session.flush()
    item = ReceiptItem(
        household_id=household_id,
        receipt_id=receipt.id,
        position=1,
        description="Bread",
        normalized_description="bread",
        line_total=Decimal("3.00"),
        split_type="equal",
    )
    session.add(item)
    session.flush()
    return item


def _share(item: ReceiptItem, user_id: UUID, amount: str) -> ReceiptItemShare:
    return ReceiptItemShare(
        household_id=item.household_id,
        receipt_item_id=item.id,
        user_id=user_id,
        amount=Decimal(amount),
    )


def _assert_rejected(session: Session, row: object) -> None:
    savepoint = session.begin_nested()
    session.add(row)
    with pytest.raises(IntegrityError):
        session.flush()
    savepoint.rollback()


def test_shares_are_deleted_with_their_line(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    other = isolated_household.add_member()
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )
    session.add_all(
        [
            _share(item, isolated_household.user_id, "1.50"),
            _share(item, other, "1.50"),
        ]
    )
    session.flush()

    session.execute(delete(ReceiptItem).where(ReceiptItem.id == item.id))
    session.expunge_all()

    remaining = session.scalars(
        select(ReceiptItemShare).where(ReceiptItemShare.receipt_item_id == item.id)
    ).all()
    assert remaining == []


def test_a_member_gets_at_most_one_share_per_line(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )
    session.add(_share(item, isolated_household.user_id, "1.50"))
    session.flush()

    _assert_rejected(session, _share(item, isolated_household.user_id, "1.50"))


def test_shares_belong_to_household_members_only(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    outsider = User(
        auth_subject=f"split-model-test:{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name="Outsider",
    )
    session.add(outsider)
    session.flush()
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )

    _assert_rejected(session, _share(item, outsider.id, "3.00"))


def test_split_type_is_constrained(isolated_household: IsolatedHousehold) -> None:
    session = isolated_household.session
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )
    savepoint = session.begin_nested()
    item.split_type = "halves"
    with pytest.raises(IntegrityError):
        session.flush()
    savepoint.rollback()


def test_bill_split_rows_go_with_their_receipt(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )
    receipt = session.get(Receipt, item.receipt_id)
    assert receipt is not None
    receipt.split_type = "fixed"
    item.split_type = "bill"
    session.add(
        ReceiptBillSplit(
            household_id=receipt.household_id,
            receipt_id=receipt.id,
            user_id=isolated_household.user_id,
            input_value=Decimal("3.00"),
        )
    )
    session.flush()
    _assert_rejected(
        session,
        ReceiptBillSplit(
            household_id=receipt.household_id,
            receipt_id=receipt.id,
            user_id=isolated_household.user_id,
        ),
    )

    session.execute(delete(Receipt).where(Receipt.id == receipt.id))
    session.expunge_all()

    assert session.scalars(select(ReceiptBillSplit)).all() == []


def test_receipt_split_type_is_constrained(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    item = _receipt_with_item(
        session, isolated_household.household_id, isolated_household.user_id
    )
    receipt = session.get(Receipt, item.receipt_id)
    assert receipt is not None
    savepoint = session.begin_nested()
    receipt.split_type = "bill"
    with pytest.raises(IntegrityError):
        session.flush()
    savepoint.rollback()


def _settlement(
    isolated_household: IsolatedHousehold,
    *,
    to_user_id: UUID,
    amount: str = "5.00",
    currency: str = "EUR",
) -> Settlement:
    return Settlement(
        household_id=isolated_household.household_id,
        from_user_id=isolated_household.user_id,
        to_user_id=to_user_id,
        amount=Decimal(amount),
        currency=currency,
        settled_on=date(2026, 12, 7),
        created_by_user_id=isolated_household.user_id,
    )


def test_settlement_round_trip(isolated_household: IsolatedHousehold) -> None:
    session = isolated_household.session
    other = isolated_household.add_member()
    settlement = _settlement(isolated_household, to_user_id=other)
    session.add(settlement)
    session.flush()

    assert settlement.id is not None
    assert settlement.created_at is not None


@pytest.mark.parametrize(
    ("to_self", "amount", "currency"),
    [
        (True, "5.00", "EUR"),
        (False, "0.00", "EUR"),
        (False, "-1.00", "EUR"),
        (False, "5.00", "eur"),
    ],
)
def test_settlement_constraints(
    isolated_household: IsolatedHousehold,
    to_self: bool,
    amount: str,
    currency: str,
) -> None:
    other = isolated_household.add_member()
    to_user_id = isolated_household.user_id if to_self else other

    _assert_rejected(
        isolated_household.session,
        _settlement(
            isolated_household,
            to_user_id=to_user_id,
            amount=amount,
            currency=currency,
        ),
    )
