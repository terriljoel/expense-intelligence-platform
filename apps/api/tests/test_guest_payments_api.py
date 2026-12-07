"""Guests pay, split and settle (spec G6-G9; specs/guest-members/spec.md)."""

from uuid import UUID, uuid4

from sqlalchemy import select

from app.models import AuditEvent, Household, HouseholdMember, PaymentMethod, User
from tests.households import IsolatedHousehold


def _guest(household: IsolatedHousehold, name: str = "Sam") -> str:
    response = household.client.post("/household/guests", json={"display_name": name})
    assert response.status_code == 201, response.text
    return response.json()["user_id"]


def _receipt(household: IsolatedHousehold, total: str = "30.00") -> str:
    client = household.client
    receipt_id = client.post(
        "/receipts",
        json={"purchase_date": "2026-12-01", "currency": "EUR", "stated_total": total},
    ).json()["id"]
    response = client.post(
        f"/receipts/{receipt_id}/items",
        json={
            "position": 1,
            "line_type": "product",
            "description": "Dinner",
            "line_total": total,
        },
    )
    assert response.status_code == 201, response.text
    return receipt_id


def _pay_as_guest(
    household: IsolatedHousehold, receipt_id: str, guest_id: str, amount: str
):
    return household.client.post(
        f"/receipts/{receipt_id}/payments",
        json={"paid_by_guest_id": guest_id, "amount": amount},
    )


def test_member_records_that_a_guest_paid(
    isolated_household: IsolatedHousehold,
) -> None:
    member = isolated_household.add_member()
    isolated_household.act_as("member", user_id=member)
    guest = _guest(isolated_household)
    receipt_id = _receipt(isolated_household)

    response = _pay_as_guest(isolated_household, receipt_id, guest, "30.00")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_id"] == guest
    assert body["payment_method_id"] is None
    assert body["payer_display_name"] == "Sam"
    actor = isolated_household.session.scalar(
        select(AuditEvent.actor_user_id).where(
            AuditEvent.receipt_id == UUID(receipt_id),
            AuditEvent.event_type == "payment_added",
        )
    )
    assert actor == member
    # G8: everyone sees it.
    isolated_household.act_as("member", user_id=isolated_household.add_member())
    listed = isolated_household.client.get(f"/receipts/{receipt_id}/payments").json()
    assert [p["user_id"] for p in listed] == [guest]


def test_invalid_guest_payments_are_rejected(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    client = isolated_household.client
    receipt_id = _receipt(isolated_household)
    guest = _guest(isolated_household)
    removed = _guest(isolated_household, "Kim")
    client.delete(f"/household/guests/{removed}")
    member = isolated_household.add_member()
    other = Household(name=f"Other {uuid4().hex[:8]}")
    stranger = User(auth_subject=f"guest:{uuid4()}", display_name="Stranger")
    session.add_all([other, stranger])
    session.flush()
    session.add(
        HouseholdMember(household_id=other.id, user_id=stranger.id, role="guest")
    )
    session.flush()
    method_id = session.scalar(
        select(PaymentMethod.id).where(
            PaymentMethod.user_id == isolated_household.user_id
        )
    )

    for payer in (removed, str(member), str(stranger.id), str(uuid4())):
        assert (
            _pay_as_guest(isolated_household, receipt_id, payer, "1.00").status_code
            == 422
        )
    both = {
        "paid_by_guest_id": guest,
        "payment_method_id": str(method_id or uuid4()),
        "amount": "1",
    }
    assert client.post(f"/receipts/{receipt_id}/payments", json=both).status_code == 422
    neither = {"amount": "1.00"}
    assert (
        client.post(f"/receipts/{receipt_id}/payments", json=neither).status_code == 422
    )


def test_any_member_can_edit_and_delete_a_guest_payment(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    guest = _guest(isolated_household)
    receipt_id = _receipt(isolated_household)
    payment_id = _pay_as_guest(isolated_household, receipt_id, guest, "10.00").json()[
        "id"
    ]
    isolated_household.act_as("member", user_id=isolated_household.add_member())

    response = client.patch(
        f"/receipts/{receipt_id}/payments/{payment_id}", json={"amount": "30.00"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["amount"] == "30.00"
    assert response.json()["user_id"] == guest
    assert (
        client.delete(f"/receipts/{receipt_id}/payments/{payment_id}").status_code
        == 204
    )


def test_guest_paid_dinner_split_balance_and_settle(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = str(isolated_household.user_id)
    guest = _guest(isolated_household)
    receipt_id = _receipt(isolated_household)
    assert (
        _pay_as_guest(isolated_household, receipt_id, guest, "30.00").status_code == 201
    )
    response = client.put(
        f"/receipts/{receipt_id}/split",
        json={
            "split_type": "equal",
            "shares": [{"user_id": owner}, {"user_id": guest}],
        },
    )
    assert response.status_code == 200, response.text  # G6
    assert client.post(f"/receipts/{receipt_id}/approve").status_code == 200

    (eur,) = client.get("/balances").json()
    nets = {m["user_id"]: m["net"] for m in eur["members"]}
    assert nets == {owner: "-15.00", guest: "15.00"}  # G9: I owe Sam 15

    settle = client.post(
        "/settlements",
        json={
            "from_user_id": owner,
            "to_user_id": guest,
            "amount": "15.00",
            "currency": "EUR",
        },
    )
    assert settle.status_code == 201, settle.text
    (eur,) = client.get("/balances").json()
    assert {m["user_id"]: m["net"] for m in eur["members"]} == {
        owner: "0.00",
        guest: "0.00",
    }
