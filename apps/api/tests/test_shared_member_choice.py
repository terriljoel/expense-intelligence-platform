"""People in several households choose where bills and shares go (specs/groups GR14, GR15).

Jana owns the Müller household and is also a real member of ours.
"""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.models import HouseholdMember, Receipt
from tests.households import IsolatedHousehold
from tests.test_group_balance import _method
from tests.test_household_links_api import Other, _as_other, _link, _other
from tests.test_member_spending import DECEMBER, _receipt


def _dual(household: IsolatedHousehold) -> Other:
    """Link Müller, then make Jana (its owner) a member of ours too."""
    other = _other(household)
    _link(household, other)
    membership = household.session.get(
        HouseholdMember, (household.household_id, other.owner)
    )
    assert membership is not None and membership.role == "linked"
    membership.role = "member"
    household.session.flush()
    return other


def _month_expense(household: IsolatedHousehold, **params: str) -> Decimal:
    response = household.client.get("/dashboard", params={**DECEMBER, **params})
    assert response.status_code == 200, response.text
    return Decimal(response.json()["month_expense"])


def _both(household: IsolatedHousehold, other: Other) -> tuple[Decimal, Decimal]:
    """(our month expense, Müller's month expense)."""
    household.act_as()
    ours = _month_expense(household)
    _as_other(household, other)
    theirs = _month_expense(household)
    household.act_as()
    return ours, theirs


def _shared_pizza(household: IsolatedHousehold, jana: UUID) -> UUID:
    """€20 paid by me, split equally with Jana; returns the receipt id."""
    _receipt(
        household,
        ["20.00"],
        household.user_id,
        {
            "split_type": "equal",
            "shares": [{"user_id": str(household.user_id)}, {"user_id": str(jana)}],
        },
    )
    receipt_id = household.session.scalar(
        select(Receipt.id).where(Receipt.household_id == household.household_id)
    )
    assert receipt_id is not None
    return receipt_id


def _choose(
    household: IsolatedHousehold, receipt_id: UUID, household_id: UUID | None
) -> int:
    return household.client.put(
        f"/receipts/{receipt_id}/my-share",
        json={"household_id": str(household_id) if household_id else None},
    ).status_code


# GR15


def test_a_dual_members_share_counts_once_by_default(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    _shared_pizza(isolated_household, other.owner)

    assert _both(isolated_household, other) == (Decimal("20.00"), Decimal("0.00"))


def test_my_share_can_count_in_my_other_household(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    receipt_id = _shared_pizza(isolated_household, other.owner)

    _as_other(isolated_household, other)  # Jana, acting in Müller
    chosen = _choose(isolated_household, receipt_id, other.household_id)
    jana_there = _month_expense(isolated_household, person_id=str(other.owner))

    assert chosen == 204
    assert jana_there == Decimal("10.00")
    assert _both(isolated_household, other) == (Decimal("10.00"), Decimal("10.00"))
    # Not a ledger choice: in our balances Jana still owes me €10.
    (eur,) = isolated_household.client.get("/balances").json()
    assert {m["user_id"]: m["net"] for m in eur["members"]}[str(other.owner)] == (
        "-10.00"
    )

    _as_other(isolated_household, other)
    assert _choose(isolated_household, receipt_id, None) == 204  # back to default
    assert _both(isolated_household, other) == (Decimal("20.00"), Decimal("0.00"))


def test_only_my_own_share_and_my_own_households(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    receipt_id = _shared_pizza(isolated_household, other.owner)
    alex = isolated_household.add_member()

    # I (Terril) do not belong to Müller.
    assert _choose(isolated_household, receipt_id, other.household_id) == 422
    # Alex has no share in the pizza.
    isolated_household.act_as("member", user_id=alex)
    assert (
        _choose(isolated_household, receipt_id, isolated_household.household_id) == 404
    )


def test_a_linked_receipt_is_not_counted_twice(
    isolated_household: IsolatedHousehold,
) -> None:
    """Jana belongs to us and to Müller; both are linked to a third household."""
    other = _dual(isolated_household)
    third = _other(isolated_household, "Schmidt")
    _link(isolated_household, third)
    client = isolated_household.client
    _as_other(isolated_household, other)
    request = client.post("/household-links", json={"email": third.owner_email})
    assert request.status_code == 202
    (incoming,) = [
        link
        for link in client.get("/household-links").json()
        if link["status"] == "pending"
    ]
    _as_other(isolated_household, third)
    assert client.post(f"/household-links/{incoming['id']}/accept").status_code == 204
    _receipt(  # Schmidt's €30, €12 of it Jana's
        isolated_household,
        ["30.00"],
        third.owner,
        {
            "split_type": "fixed",
            "shares": [
                {"user_id": str(third.owner), "value": "18.00"},
                {"user_id": str(other.owner), "value": "12.00"},
            ],
        },
        household_id=third.household_id,
    )
    receipt_id = isolated_household.session.scalar(
        select(Receipt.id).where(Receipt.household_id == third.household_id)
    )
    assert receipt_id is not None

    ours, theirs = _both(isolated_household, other)
    assert ours + theirs == Decimal("12.00")

    _as_other(isolated_household, other)
    assert _choose(isolated_household, receipt_id, other.household_id) == 204
    assert _both(isolated_household, other) == (Decimal("0.00"), Decimal("12.00"))


def test_a_group_default_and_a_per_bill_change(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    client = isolated_household.client
    group = client.post("/groups", json={"name": "Lisbon trip"}).json()
    client.post(f"/groups/{group['id']}/people", json={"user_id": str(other.owner)})
    receipt_id = _shared_pizza(isolated_household, other.owner)
    assert (
        client.put(f"/receipts/{receipt_id}/group", json={"group_id": group["id"]})
    ).status_code == 200

    _as_other(isolated_household, other)
    default = client.put(
        f"/groups/{group['id']}/my-share",
        json={"household_id": str(other.household_id)},
    )
    seen = client.get(f"/groups/{group['id']}").json()["my_share_household_id"]
    assert default.status_code == 204
    assert seen == str(other.household_id)
    assert _both(isolated_household, other) == (Decimal("10.00"), Decimal("10.00"))

    _as_other(isolated_household, other)
    assert (
        _choose(isolated_household, receipt_id, isolated_household.household_id) == 204
    )
    bills = client.get(f"/groups/{group['id']}/bills").json()
    assert bills[0]["my_share_household_id"] == str(isolated_household.household_id)
    assert _both(isolated_household, other) == (Decimal("20.00"), Decimal("0.00"))


# GR14


def test_record_a_bill_in_my_other_household(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    client = isolated_household.client
    group = client.post("/groups", json={"name": "Lisbon trip"}).json()
    client.post(f"/groups/{group['id']}/people", json={"user_id": str(other.owner)})
    card = _method(isolated_household, other.household_id, other.owner)
    body = {
        "description": "Boat tour",
        "amount": "96.00",
        "purchase_date": "2026-12-05",
        "payer_user_id": str(other.owner),
        "payment_method_id": str(card),
        "shares": [
            {"user_id": str(isolated_household.user_id)},
            {"user_id": str(other.owner)},
        ],
    }
    # Jana is acting in our household, and records the bill in Müller.
    isolated_household.act_as("member", user_id=other.owner)

    elsewhere = client.post(
        f"/groups/{group['id']}/bills",
        json={**body, "record_in_household_id": str(other.household_id)},
    )
    not_hers = client.post(
        f"/groups/{group['id']}/bills",
        json={**body, "record_in_household_id": str(UUID(int=1))},
    )

    assert elsewhere.status_code == 201, elsewhere.text
    assert elsewhere.json()["household_id"] == str(other.household_id)
    assert not_hers.status_code == 422


def test_my_payment_methods_in_my_other_household(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _dual(isolated_household)
    client = isolated_household.client
    group = client.post("/groups", json={"name": "Lisbon trip"}).json()
    client.post(f"/groups/{group['id']}/people", json={"user_id": str(other.owner)})
    card = _method(isolated_household, other.household_id, other.owner)
    _method(isolated_household, other.household_id, other.member)  # not hers

    isolated_household.act_as("member", user_id=other.owner)
    hers = client.get(
        f"/groups/{group['id']}/my-payment-methods",
        params={"household_id": str(other.household_id)},
    )
    isolated_household.act_as()
    mine_there = client.get(
        f"/groups/{group['id']}/my-payment-methods",
        params={"household_id": str(other.household_id)},
    )

    assert [method["id"] for method in hers.json()] == [str(card)]
    assert mine_there.status_code == 404
