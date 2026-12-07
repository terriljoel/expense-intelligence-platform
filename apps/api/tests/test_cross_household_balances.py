"""Splits, balances and settle-ups across linked households (cross-household X7-X11)."""

from decimal import Decimal
from uuid import UUID

from app.models import Household
from tests.households import IsolatedHousehold
from tests.test_household_links_api import Other, _as_other, _link, _other
from tests.test_member_spending import _receipt


def _pizza(household: IsolatedHousehold, other: Other, alex: UUID) -> None:
    """€39 paid by me, split equally between me, Alex and Jana (other.owner)."""
    _receipt(
        household,
        ["39.00"],
        household.user_id,
        {
            "split_type": "equal",
            "shares": [
                {"user_id": str(u)} for u in (household.user_id, alex, other.owner)
            ],
        },
    )


def _setup(household: IsolatedHousehold) -> tuple[Other, UUID, UUID]:
    alex = household.add_member()
    other = _other(household)
    link_id = _link(household, other)
    _pizza(household, other, alex)
    return other, alex, link_id


def test_linked_people_are_listed_and_can_share_a_bill(
    isolated_household: IsolatedHousehold,
) -> None:
    other, _, _ = _setup(isolated_household)
    name = isolated_household.session.get(Household, other.household_id)
    assert name is not None

    members = isolated_household.client.get("/household/members").json()

    (jana,) = [m for m in members if m["user_id"] == str(other.owner)]
    assert jana["role"] == "linked"
    assert jana["linked_household_name"] == name.name
    assert jana["email"] is None  # X7: another household's email stays private
    assert str(other.guest) not in {m["user_id"] for m in members}


def test_linked_people_cannot_pay_here(isolated_household: IsolatedHousehold) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)
    receipt = isolated_household.client.post(
        "/receipts",
        json={"purchase_date": "2026-12-05", "currency": "EUR", "stated_total": "5"},
    ).json()

    response = isolated_household.client.post(
        f"/receipts/{receipt['id']}/payments",
        json={"paid_by_guest_id": str(other.owner), "amount": "5.00"},
    )

    assert response.status_code == 422


def test_my_balances_show_them_with_their_household(
    isolated_household: IsolatedHousehold,
) -> None:
    other, alex, _ = _setup(isolated_household)

    (eur,) = isolated_household.client.get("/balances").json()

    rows = {m["user_id"]: m for m in eur["members"]}
    assert rows[str(other.owner)]["net"] == "-13.00"
    assert rows[str(other.owner)]["household_name"] is not None
    assert rows[str(alex)]["household_name"] is None
    assert str(other.member) not in rows  # linked, but shares nothing yet
    assert sum(Decimal(m["net"]) for m in eur["members"]) == 0


def test_their_side_sees_what_they_owe_and_to_whom(
    isolated_household: IsolatedHousehold,
) -> None:
    other, _, _ = _setup(isolated_household)

    _as_other(isolated_household, other, "member")
    (entry,) = isolated_household.client.get("/balances/linked").json()

    assert entry["household_id"] == str(isolated_household.household_id)
    assert entry["currency"] == "EUR"
    assert [(m["user_id"], m["net"]) for m in entry["ours"]] == [
        (str(other.owner), "-13.00")
    ]
    # Only who to settle with: me (+26.00), not Alex who owes too.
    assert entry["counterparts"] == [
        {
            "user_id": str(isolated_household.user_id),
            "display_name": "Isolated Test Owner",
            "net": "26.00",
        }
    ]
    isolated_household.act_as()
    assert isolated_household.client.get("/balances/linked").json() == []


def test_settle_up_from_their_side(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    other, alex, _ = _setup(isolated_household)
    me = isolated_household.user_id
    mine = str(isolated_household.household_id)

    def settle(from_user: UUID, to_user: UUID, ledger: str = mine) -> int:
        return client.post(
            "/settlements",
            json={
                "from_user_id": str(from_user),
                "to_user_id": str(to_user),
                "amount": "13.00",
                "currency": "EUR",
                "ledger_household_id": ledger,
            },
        ).status_code

    _as_other(isolated_household, other, "member")  # not a party, not an owner
    assert settle(other.owner, me) == 403
    _as_other(isolated_household, other)
    assert settle(alex, me) == 422  # neither is from their household
    assert settle(other.owner, me) == 201

    (entry,) = client.get("/balances/linked").json()
    assert [m["net"] for m in entry["ours"]] == ["0.00"]
    assert [s["amount"] for s in entry["settlements"]] == ["13.00"]
    isolated_household.act_as()
    (eur,) = client.get("/balances").json()
    rows = {m["user_id"]: m["net"] for m in eur["members"]}
    assert rows[str(other.owner)] == "0.00"
    assert rows[str(me)] == "13.00"  # Alex still owes me


def test_a_household_that_is_not_linked_gets_nothing(
    isolated_household: IsolatedHousehold,
) -> None:
    other, _, _ = _setup(isolated_household)
    stranger = _other(isolated_household, "Stranger")

    _as_other(isolated_household, stranger)
    response = isolated_household.client.post(
        "/settlements",
        json={
            "from_user_id": str(stranger.owner),
            "to_user_id": str(isolated_household.user_id),
            "amount": "1.00",
            "currency": "EUR",
            "ledger_household_id": str(isolated_household.household_id),
        },
    )

    assert response.status_code == 422
    assert isolated_household.client.get("/balances/linked").json() == []
    del other


def test_after_unlinking_history_stays_but_no_new_splits(
    isolated_household: IsolatedHousehold,
) -> None:
    other, alex, link_id = _setup(isolated_household)
    client = isolated_household.client
    assert client.post(f"/household-links/{link_id}/unlink").status_code == 204

    receipt = client.post(
        "/receipts",
        json={"purchase_date": "2026-12-06", "currency": "EUR", "stated_total": "0"},
    ).json()
    client.post(
        f"/receipts/{receipt['id']}/items",
        json={
            "position": 1,
            "line_type": "product",
            "description": "x",
            "line_total": "6.00",
        },
    )
    refused = client.put(
        f"/receipts/{receipt['id']}/split",
        json={"split_type": "equal", "shares": [{"user_id": str(other.owner)}]},
    )

    assert refused.status_code == 422
    _as_other(isolated_household, other)
    (entry,) = client.get("/balances/linked").json()
    assert [m["net"] for m in entry["ours"]] == ["-13.00"]
    del alex
