"""Spending per member and the person view (spec dashboard-and-products D1, D7-D10)."""

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, update

from app.models import Receipt, ReceiptPayment
from tests.households import IsolatedHousehold

DECEMBER = {"year": 2026, "month": 12}


def _receipt(
    household: IsolatedHousehold,
    lines: list[str],
    payer: UUID,
    split: dict[str, Any] | None = None,
    *,
    purchase_date: str = "2026-12-05",
    status: str = "approved",
    category: str = "groceries",
    household_id: UUID | None = None,
) -> None:
    """A receipt in the acting household (`household_id` when acting elsewhere)."""
    client = household.client
    total = str(sum(Decimal(line) for line in lines))
    response = client.post(
        "/receipts",
        json={
            "purchase_date": purchase_date,
            "currency": "EUR",
            "stated_total": total,
            "category": category,
        },
    )
    assert response.status_code == 201, response.text
    receipt_id = response.json()["id"]
    for position, line_total in enumerate(lines, start=1):
        response = client.post(
            f"/receipts/{receipt_id}/items",
            json={
                "position": position,
                "line_type": "product",
                "description": f"Line {position}",
                "line_total": line_total,
            },
        )
        assert response.status_code == 201, response.text
    if split is not None:
        response = client.put(f"/receipts/{receipt_id}/split", json=split)
        assert response.status_code == 200, response.text
    household.session.add(
        ReceiptPayment(
            household_id=household_id or household.household_id,
            receipt_id=UUID(receipt_id),
            user_id=payer,
            amount=Decimal(total),
        )
    )
    values: dict[str, Any] = {"status": status}
    if status == "approved":
        values["approved_at"] = func.now()
    household.session.execute(
        update(Receipt).where(Receipt.id == UUID(receipt_id)).values(**values)
    )
    household.session.flush()


def test_each_persons_share_highest_first(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    response = client.post("/household/guests", json={"display_name": "Sam"})
    assert response.status_code == 201, response.text
    guest = UUID(response.json()["user_id"])

    _receipt(
        isolated_household,
        ["10.00", "20.00"],
        owner,
        {
            "split_type": "fixed",
            "shares": [
                {"user_id": str(owner), "value": "10.00"},
                {"user_id": str(member), "value": "20.00"},
            ],
        },
    )
    _receipt(  # dinner with the guest, paid by the owner
        isolated_household,
        ["9.00"],
        owner,
        {
            "split_type": "equal",
            "shares": [{"user_id": str(u)} for u in (owner, member, guest)],
        },
    )
    _receipt(isolated_household, ["4.00"], member)  # unsplit: the payer's
    _receipt(isolated_household, ["50.00"], owner, status="draft")
    _receipt(isolated_household, ["70.00"], owner, purchase_date="2026-11-30")

    body = client.get("/dashboard", params=DECEMBER).json()

    rows = [
        (row["user_id"], row["amount"], row["is_guest"])
        for row in body["member_spending"]
    ]
    assert rows == [
        (str(member), "27.00", False),
        (str(owner), "13.00", False),
        (str(guest), "3.00", True),
    ]
    assert sum(Decimal(amount) for _, amount, _ in rows) == Decimal(
        body["month_expense"]
    )


def test_no_approved_receipts_means_no_rows(
    isolated_household: IsolatedHousehold,
) -> None:
    body = isolated_household.client.get("/dashboard", params=DECEMBER).json()

    assert body["member_spending"] == []


def _scenario(household: IsolatedHousehold) -> tuple[UUID, UUID, UUID]:
    """Owner, member and guest Sam with December and November receipts."""
    owner = household.user_id
    member = household.add_member()
    response = household.client.post("/household/guests", json={"display_name": "Sam"})
    assert response.status_code == 201, response.text
    guest = UUID(response.json()["user_id"])
    _receipt(
        household,
        ["10.00", "20.00"],
        owner,
        {
            "split_type": "fixed",
            "shares": [
                {"user_id": str(owner), "value": "10.00"},
                {"user_id": str(member), "value": "20.00"},
            ],
        },
        purchase_date="2026-12-02",
    )
    _receipt(
        household,
        ["9.00"],
        owner,
        {
            "split_type": "equal",
            "shares": [{"user_id": str(u)} for u in (owner, member, guest)],
        },
        purchase_date="2026-12-09",
        category="dining",
    )
    _receipt(household, ["4.00"], member, category="other")
    _receipt(household, ["70.00"], owner, purchase_date="2026-11-30")
    _receipt(household, ["50.00"], owner, status="draft")
    income = household.client.post(
        "/income",
        json={
            "source": "Employer",
            "income_type": "salary",
            "received_date": "2026-12-01",
            "amount": "100.00",
            "currency": "EUR",
            "destination_payment_method_id": None,
        },
    )
    assert income.status_code == 201, income.text
    return owner, member, guest


def _view(household: IsolatedHousehold, person: UUID) -> dict[str, Any]:
    response = household.client.get(
        "/dashboard", params={**DECEMBER, "person_id": str(person)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_person_view_uses_their_share(isolated_household: IsolatedHousehold) -> None:
    owner, member, guest = _scenario(isolated_household)

    mine = _view(isolated_household, owner)

    assert mine["person_id"] == str(owner)
    assert mine["month_expense"] == "13.00"  # 10 + 3
    assert mine["previous_month_expense"] == "70.00"
    assert mine["year_expense"] == "83.00"
    assert mine["receipt_count"] == 2
    assert mine["largest_receipt"] == "10.00"
    assert mine["average_receipt"] == "6.50"
    assert mine["month_income"] == "100.00"
    assert mine["month_balance"] == "87.00"
    assert [(c["category"], c["amount"]) for c in mine["categories"]] == [
        ("groceries", "10.00"),
        ("dining", "3.00"),
    ]
    december = mine["monthly_trend"][11]
    assert (december["expense"], december["household_expense"]) == ("13.00", "43.00")
    assert mine["household_month_expense"] == "43.00"
    assert mine["daily_spending"][1]["amount"] == "10.00"  # 2 December
    assert mine["daily_spending"][8]["amount"] == "3.00"
    assert mine["weekly_spending"][1]["amount"] == "3.00"
    assert [(m["name"], m["amount"]) for m in mine["top_merchants_month"]] == [
        ("Unspecified merchant", "13.00")
    ]
    # Owner paid 39 + 70 and consumed 13 + 70: the others owe 26.
    assert mine["person_net_balance"] == "26.00"

    theirs = _view(isolated_household, member)
    assert theirs["month_expense"] == "27.00"
    assert theirs["month_income"] == "0.00"
    assert theirs["person_net_balance"] == "-23.00"  # paid 4, consumed 27

    sam = _view(isolated_household, guest)
    assert (sam["month_expense"], sam["person_is_guest"]) == ("3.00", True)
    assert sam["month_change_percentage"] is None


def test_household_view_is_unchanged(isolated_household: IsolatedHousehold) -> None:
    _scenario(isolated_household)

    body = isolated_household.client.get("/dashboard", params=DECEMBER).json()

    assert body["month_expense"] == "43.00"
    assert body["person_id"] is None
    assert body["monthly_trend"][11]["household_expense"] is None


def test_products_stay_household_wide(isolated_household: IsolatedHousehold) -> None:
    owner, _, _ = _scenario(isolated_household)
    household = isolated_household.client.get("/dashboard", params=DECEMBER).json()

    mine = _view(isolated_household, owner)

    assert mine["top_products"] == household["top_products"]


def test_unknown_person_is_404(isolated_household: IsolatedHousehold) -> None:
    for path in ("/dashboard", "/dashboard/export.csv"):
        response = isolated_household.client.get(
            path, params={**DECEMBER, "person_id": str(uuid4())}
        )
        assert response.status_code == 404, path


def test_csv_export_names_the_person(isolated_household: IsolatedHousehold) -> None:
    owner, _, _ = _scenario(isolated_household)

    response = isolated_household.client.get(
        "/dashboard/export.csv", params={**DECEMBER, "person_id": str(owner)}
    )

    assert response.status_code == 200
    assert "Share of " in response.text
    assert "Month expense,13.00" in response.text
