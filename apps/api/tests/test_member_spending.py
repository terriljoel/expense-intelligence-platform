"""Spending per member on the dashboard (spec dashboard-and-products D1)."""

from decimal import Decimal
from typing import Any
from uuid import UUID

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
) -> None:
    client = household.client
    total = str(sum(Decimal(line) for line in lines))
    response = client.post(
        "/receipts",
        json={"purchase_date": purchase_date, "currency": "EUR", "stated_total": total},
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
            household_id=household.household_id,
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
