"""Group bills, balance, settle-ups (specs/groups GR4-GR9).

The scenario is the Lisbon trip of the mockup: Terril and Alex of this
household, Jana and Max of the linked Müller household.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.models import PaymentMethod, Receipt
from tests.households import IsolatedHousehold
from tests.test_household_links_api import Other, _link, _other, _person
from tests.test_member_spending import DECEMBER, _receipt


@dataclass(frozen=True)
class Trip:
    group_id: str
    terril: UUID
    alex: UUID
    jana: UUID
    max: UUID
    other: Other
    methods: dict[UUID, UUID]


def _method(household: IsolatedHousehold, household_id: UUID, user_id: UUID) -> UUID:
    method = PaymentMethod(
        household_id=household_id,
        user_id=user_id,
        name="Card",
        method_type="debit_card",
    )
    household.session.add(method)
    household.session.flush()
    return method.id


def _trip(household: IsolatedHousehold) -> Trip:
    alex = household.add_member()
    other = _other(household)
    _link(household, other)
    group = household.client.post(
        "/groups", json={"name": "Lisbon trip", "currency": "EUR"}
    ).json()
    for user_id in (alex, other.owner, other.member):
        response = household.client.post(
            f"/groups/{group['id']}/people", json={"user_id": str(user_id)}
        )
        assert response.status_code == 204, response.text
    methods = {
        household.user_id: _method(
            household, household.household_id, household.user_id
        ),
        alex: _method(household, household.household_id, alex),
        other.owner: _method(household, other.household_id, other.owner),
        other.member: _method(household, other.household_id, other.member),
    }
    return Trip(
        group["id"], household.user_id, alex, other.owner, other.member, other, methods
    )


def _act(household: IsolatedHousehold, trip: Trip, user_id: UUID) -> None:
    if user_id == trip.terril:
        household.act_as()
    elif user_id == trip.alex:
        household.act_as("member", user_id=trip.alex)
    else:
        role = "owner" if user_id == trip.jana else "member"
        household.act_as(role, user_id=user_id, household_id=trip.other.household_id)


def _bill(
    household: IsolatedHousehold,
    trip: Trip,
    description: str,
    amount: str,
    payer: UUID,
    shares: list[UUID] | None = None,
    **extra: Any,
) -> Any:
    _act(household, trip, payer)
    people = shares or [trip.terril, trip.alex, trip.jana, trip.max]
    body = {
        "description": description,
        "amount": amount,
        "purchase_date": "2026-12-05",
        "payer_user_id": str(payer),
        "payment_method_id": str(trip.methods[payer]),
        "split_type": "equal",
        "shares": [{"user_id": str(user_id)} for user_id in people],
        **extra,
    }
    response = household.client.post(f"/groups/{trip.group_id}/bills", json=body)
    household.act_as()
    return response


def _lisbon(household: IsolatedHousehold) -> Trip:
    trip = _trip(household)
    for args in (
        ("Apartment", "640.00", trip.terril),
        ("Car rental", "200.00", trip.max),
        ("Groceries", "80.00", trip.alex),
        ("Dinner, Time Out Market", "180.00", trip.jana),
        ("Fado tickets", "120.00", trip.terril, [trip.terril, trip.alex, trip.jana]),
        ("Taxi", "20.00", trip.jana, [trip.jana, trip.max]),
    ):
        response = _bill(household, trip, *args)
        assert response.status_code == 201, response.text
    return trip


def _balance(household: IsolatedHousehold, trip: Trip) -> dict:
    response = household.client.get(f"/groups/{trip.group_id}/balance")
    assert response.status_code == 200, response.text
    return response.json()


# GR4, GR5


def test_bills_are_recorded_where_the_payer_lives(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _lisbon(isolated_household)

    bills = isolated_household.client.get(f"/groups/{trip.group_id}/bills").json()

    assert len(bills) == 6
    by_name = {bill["description"]: bill for bill in bills}
    car = by_name["Car rental"]
    assert car["household_id"] == str(trip.other.household_id)
    assert car["is_ours"] is False
    assert car["status"] == "approved"
    assert [p["user_id"] for p in car["paid_by"]] == [str(trip.max)]
    assert {p["amount"] for p in car["shares"]} == {"50.00"}
    assert by_name["Apartment"]["is_ours"] is True
    assert "items" not in car and "notes" not in car


def test_a_bill_must_stay_within_the_group(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _trip(isolated_household)
    stranger = isolated_household.add_member()  # in the household, not the group

    outsider_share = _bill(
        isolated_household, trip, "Snacks", "9.00", trip.terril, [trip.terril, stranger]
    )
    linked_payer = _bill(
        isolated_household,
        trip,
        "Fuel",
        "30.00",
        trip.terril,
        payer_user_id=str(trip.jana),  # Jana pays in her own household, not here
    )
    no_method = _bill(
        isolated_household,
        trip,
        "Ice cream",
        "6.00",
        trip.terril,
        payment_method_id=None,
    )

    assert outsider_share.status_code == 422
    assert linked_payer.status_code == 422
    assert no_method.status_code == 422
    assert isolated_household.client.get(f"/groups/{trip.group_id}/bills").json() == []


def test_a_guest_can_pay_without_a_payment_method(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _trip(isolated_household)
    guest = _person(isolated_household, isolated_household.household_id, "guest")
    isolated_household.client.post(
        f"/groups/{trip.group_id}/people", json={"user_id": str(guest)}
    )
    trip.methods[guest] = None  # type: ignore[assignment]

    response = isolated_household.client.post(
        f"/groups/{trip.group_id}/bills",
        json={
            "description": "Museum",
            "amount": "24.00",
            "purchase_date": "2026-12-05",
            "payer_user_id": str(guest),
            "shares": [{"user_id": str(trip.terril)}, {"user_id": str(guest)}],
        },
    )

    assert response.status_code == 201, response.text


def test_existing_receipts_join_and_leave_a_group(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _trip(isolated_household)
    _receipt(
        isolated_household,
        ["30.00"],
        trip.terril,
        {"split_type": "equal", "shares": [{"user_id": str(trip.jana)}]},
    )
    receipt_id = isolated_household.session.scalar(
        select(Receipt.id).where(
            Receipt.household_id == isolated_household.household_id
        )
    )
    client = isolated_household.client

    joined = client.put(
        f"/receipts/{receipt_id}/group", json={"group_id": trip.group_id}
    )
    in_group = _balance(isolated_household, trip)
    household_eur = client.get("/balances").json()
    left = client.put(f"/receipts/{receipt_id}/group", json={"group_id": None})

    assert joined.status_code == 200, joined.text
    assert {p["user_id"]: p["net"] for p in in_group["people"]}[str(trip.jana)] == (
        "-30.00"
    )
    assert household_eur == []  # GR9: group money is not in household balances
    assert left.json() == {"group_id": None}
    assert _balance(isolated_household, trip)["total"] == "0.00"
    (eur,) = client.get("/balances").json()
    assert {m["user_id"]: m["net"] for m in eur["members"]}[str(trip.jana)] == "-30.00"


def test_wrong_currency_or_outsiders_cannot_join(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _trip(isolated_household)
    stranger = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["10.00"],
        trip.terril,
        {"split_type": "equal", "shares": [{"user_id": str(stranger)}]},
    )
    receipt_id = isolated_household.session.scalar(
        select(Receipt.id).where(
            Receipt.household_id == isolated_household.household_id
        )
    )

    response = isolated_household.client.put(
        f"/receipts/{receipt_id}/group", json={"group_id": trip.group_id}
    )

    assert response.status_code == 422


def test_a_closed_group_takes_no_bills(isolated_household: IsolatedHousehold) -> None:
    trip = _trip(isolated_household)
    isolated_household.client.post(f"/groups/{trip.group_id}/close")

    assert (
        _bill(isolated_household, trip, "Late", "5.00", trip.terril).status_code == 409
    )


# GR6, GR7


def test_one_balance_per_person_across_households(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _lisbon(isolated_household)

    balance = _balance(isolated_household, trip)

    rows = {p["user_id"]: p for p in balance["people"]}
    assert balance["total"] == "1240.00"
    assert {
        u: rows[str(u)]["net"] for u in (trip.terril, trip.alex, trip.jana, trip.max)
    } == {
        trip.terril: "445.00",
        trip.alex: "-235.00",
        trip.jana: "-125.00",
        trip.max: "-85.00",
    }
    assert (rows[str(trip.terril)]["paid"], rows[str(trip.terril)]["share"]) == (
        "760.00",
        "315.00",
    )
    assert rows[str(trip.max)]["household_name"].startswith("Müller")
    assert sum(Decimal(p["net"]) for p in balance["people"]) == 0
    assert [
        (s["from_user_id"], s["to_user_id"], s["amount"])
        for s in balance["suggestions"]
    ] == [
        (str(trip.alex), str(trip.terril), "235.00"),
        (str(trip.jana), str(trip.terril), "125.00"),
        (str(trip.max), str(trip.terril), "85.00"),
    ]


def test_the_other_household_sees_the_same_balance(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _lisbon(isolated_household)
    mine = _balance(isolated_household, trip)

    _act(isolated_household, trip, trip.max)
    theirs = _balance(isolated_household, trip)

    assert theirs == mine


# GR8


def test_settle_ups_clear_the_group(isolated_household: IsolatedHousehold) -> None:
    trip = _lisbon(isolated_household)
    plan = _balance(isolated_household, trip)["suggestions"]

    for transfer in plan:
        payer = UUID(transfer["from_user_id"])
        _act(isolated_household, trip, payer)
        response = isolated_household.client.post(
            f"/groups/{trip.group_id}/settlements",
            json={
                "from_user_id": transfer["from_user_id"],
                "to_user_id": transfer["to_user_id"],
                "amount": transfer["amount"],
                "settled_on": "2026-12-06",
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["group_id"] == trip.group_id
    isolated_household.act_as()

    balance = _balance(isolated_household, trip)
    assert {p["net"] for p in balance["people"]} == {"0.00"}
    assert balance["suggestions"] == []
    assert len(balance["settlements"]) == 3
    # GR9: the household ledgers do not see them.
    assert isolated_household.client.get("/balances").json() == []
    assert isolated_household.client.get("/balances/linked").json() == []


def test_a_settle_up_in_a_closed_group(isolated_household: IsolatedHousehold) -> None:
    trip = _lisbon(isolated_household)
    isolated_household.client.post(f"/groups/{trip.group_id}/close")

    _act(isolated_household, trip, trip.jana)
    response = isolated_household.client.post(
        f"/groups/{trip.group_id}/settlements",
        json={
            "from_user_id": str(trip.jana),
            "to_user_id": str(trip.terril),
            "amount": "125.00",
            "settled_on": "2026-12-06",
        },
    )

    assert response.status_code == 201, response.text


def test_only_parties_or_the_manager_record_a_settle_up(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _lisbon(isolated_household)
    body = {
        "from_user_id": str(trip.max),
        "to_user_id": str(trip.terril),
        "amount": "85.00",
        "settled_on": "2026-12-06",
    }

    _act(isolated_household, trip, trip.alex)
    by_alex = isolated_household.client.post(
        f"/groups/{trip.group_id}/settlements", json=body
    )
    isolated_household.act_as()
    by_manager = isolated_household.client.post(
        f"/groups/{trip.group_id}/settlements", json=body
    )
    outsider = isolated_household.add_member()
    isolated_household.act_as("member", user_id=outsider)
    by_outsider = isolated_household.client.post(
        f"/groups/{trip.group_id}/settlements", json=body
    )

    assert (by_alex.status_code, by_manager.status_code, by_outsider.status_code) == (
        403,
        201,
        404,
    )


# GR9


def test_dashboards_count_only_each_persons_share(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _lisbon(isolated_household)

    def month_expense(**params: str) -> str:
        response = isolated_household.client.get(
            "/dashboard", params={**DECEMBER, **params}
        )
        assert response.status_code == 200, response.text
        return response.json()["month_expense"]

    ours = month_expense()
    terril = month_expense(person_id=str(trip.terril))
    _act(isolated_household, trip, trip.jana)
    theirs = month_expense()

    assert (ours, terril, theirs) == ("630.00", "315.00", "610.00")


def test_drafts_are_checked_when_approved_and_shown_only_at_home(
    isolated_household: IsolatedHousehold,
) -> None:
    trip = _trip(isolated_household)
    stranger = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["10.00"],
        trip.terril,
        {"split_type": "equal", "shares": [{"user_id": str(stranger)}]},
        status="draft",
    )
    receipt_id = isolated_household.session.scalar(
        select(Receipt.id).where(
            Receipt.household_id == isolated_household.household_id
        )
    )
    client = isolated_household.client

    joined = client.put(
        f"/receipts/{receipt_id}/group", json={"group_id": trip.group_id}
    )
    mine = client.get(f"/groups/{trip.group_id}/bills").json()
    _act(isolated_household, trip, trip.jana)
    theirs = client.get(f"/groups/{trip.group_id}/bills").json()
    isolated_household.act_as()
    approved = client.post(f"/receipts/{receipt_id}/approve")

    assert joined.status_code == 200  # a draft is checked when it is approved
    assert [bill["status"] for bill in mine] == ["draft"]
    assert theirs == []
    assert approved.status_code == 422
    assert _balance(isolated_household, trip)["total"] == "0.00"
