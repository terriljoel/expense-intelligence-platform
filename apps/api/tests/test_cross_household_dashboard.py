"""Shared receipts and dashboards across linked households (cross-household X12-X14)."""

from decimal import Decimal
from uuid import UUID

from app.models import Household
from tests.households import IsolatedHousehold
from tests.test_household_links_api import Other, _as_other, _link, _other
from tests.test_member_spending import DECEMBER, _receipt


def _fixed(*shares: tuple[UUID, str]) -> dict[str, object]:
    return {
        "split_type": "fixed",
        "shares": [{"user_id": str(u), "value": v} for u, v in shares],
    }


def _setup(household: IsolatedHousehold) -> tuple[Other, UUID, UUID]:
    """Pizza €39 here (paid by me; me, Alex, Jana 13 each) and dinner €20 at
    Jana's (paid by Jana; Jana 12, me 8). Jana is the other household's owner."""
    me = household.user_id
    alex = household.add_member()
    other = _other(household)
    link_id = _link(household, other)
    _receipt(
        household,
        ["39.00"],
        me,
        _fixed((me, "13.00"), (alex, "13.00"), (other.owner, "13.00")),
    )
    _as_other(household, other)
    _receipt(
        household,
        ["20.00"],
        other.owner,
        _fixed((other.owner, "12.00"), (me, "8.00")),
        purchase_date="2026-12-10",
        category="dining",
        household_id=other.household_id,
    )
    _receipt(  # a draft is never shown to the other side
        household,
        ["5.00"],
        other.owner,
        _fixed((me, "5.00")),
        status="draft",
        household_id=other.household_id,
    )
    household.act_as()
    return other, alex, link_id


def _dashboard(household: IsolatedHousehold, **params: str) -> dict:
    response = household.client.get("/dashboard", params={**DECEMBER, **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_shared_receipts_are_summaries(isolated_household: IsolatedHousehold) -> None:
    other, _, _ = _setup(isolated_household)
    me = isolated_household.user_id
    names = {
        h: isolated_household.session.get(Household, h).name  # type: ignore[union-attr]
        for h in (isolated_household.household_id, other.household_id)
    }

    (dinner,) = isolated_household.client.get("/shared-receipts").json()

    assert set(dinner) == {
        "id",
        "household_id",
        "household_name",
        "merchant_name",
        "purchase_date",
        "category",
        "stated_total",
        "currency",
        "paid_by",
        "shares",
    }  # no lines, payment methods, image or notes
    assert dinner["household_name"] == names[other.household_id]
    assert (dinner["stated_total"], dinner["category"]) == ("20.00", "dining")
    assert [(p["user_id"], p["amount"]) for p in dinner["paid_by"]] == [
        (str(other.owner), "20.00")
    ]
    assert [
        (p["user_id"], p["amount"], p["household_name"]) for p in dinner["shares"]
    ] == [
        (str(other.owner), "12.00", names[other.household_id]),
        (str(me), "8.00", names[isolated_household.household_id]),
    ]

    _as_other(isolated_household, other, "member")
    (pizza,) = isolated_household.client.get("/shared-receipts").json()
    assert pizza["stated_total"] == "39.00"
    assert [p["amount"] for p in pizza["shares"]] == ["13.00", "13.00", "13.00"]


def test_each_household_counts_its_own_peoples_shares(
    isolated_household: IsolatedHousehold,
) -> None:
    other, alex, _ = _setup(isolated_household)
    me = isolated_household.user_id

    mine = _dashboard(isolated_household)

    assert mine["month_expense"] == "34.00"  # 39 - Jana's 13 + my 8 at Jana's
    assert [(c["category"], c["amount"]) for c in mine["categories"]] == [
        ("groceries", "26.00"),
        ("dining", "8.00"),
    ]
    spending = {r["user_id"]: r["amount"] for r in mine["member_spending"]}
    assert spending == {str(me): "21.00", str(alex): "13.00"}
    assert sum(Decimal(a) for a in spending.values()) == Decimal(mine["month_expense"])
    merchants = mine["top_merchants_month"]
    assert all(m["address"] is None for m in merchants)

    me_view = _dashboard(isolated_household, person_id=str(me))
    assert me_view["month_expense"] == "21.00"
    assert me_view["household_month_expense"] == "34.00"
    assert me_view["receipt_count"] == 2

    _as_other(isolated_household, other)
    theirs = _dashboard(isolated_household)
    assert theirs["month_expense"] == "25.00"  # 20 - my 8 + Jana's 13 here
    assert {r["user_id"]: r["amount"] for r in theirs["member_spending"]} == {
        str(other.owner): "25.00"
    }


def test_a_linked_person_has_no_view_here(
    isolated_household: IsolatedHousehold,
) -> None:
    other, _, _ = _setup(isolated_household)

    response = isolated_household.client.get(
        "/dashboard", params={**DECEMBER, "person_id": str(other.owner)}
    )

    assert response.status_code == 404


def test_strangers_see_nothing_and_unlinking_keeps_history(
    isolated_household: IsolatedHousehold,
) -> None:
    other, _, link_id = _setup(isolated_household)
    stranger = _other(isolated_household, "Stranger")

    _as_other(isolated_household, stranger)
    assert isolated_household.client.get("/shared-receipts").json() == []
    assert _dashboard(isolated_household)["month_expense"] == "0.00"

    isolated_household.act_as()
    assert (
        isolated_household.client.post(f"/household-links/{link_id}/unlink").status_code
        == 204
    )
    assert len(isolated_household.client.get("/shared-receipts").json()) == 1
    assert _dashboard(isolated_household)["month_expense"] == "34.00"
    del other
