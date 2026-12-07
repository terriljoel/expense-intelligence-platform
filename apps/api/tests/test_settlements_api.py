"""Balances and settle-ups (spec R5, R12-R16; specs/bill-splitting/spec.md)."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from app.models import (
    AuditEvent,
    Household,
    HouseholdMember,
    Receipt,
    ReceiptPayment,
    Settlement,
    User,
)
from tests.households import IsolatedHousehold


def _receipt(
    household: IsolatedHousehold,
    lines: list[str],
    payments: list[tuple[UUID, str]],
    *,
    split: dict[str, Any] | None = None,
    currency: str = "EUR",
    status: str = "approved",
) -> str:
    """A receipt with lines, an optional whole-bill split and payments."""
    client = household.client
    response = client.post(
        "/receipts",
        json={"purchase_date": "2026-12-01", "currency": currency, "stated_total": "0"},
    )
    assert response.status_code == 201, response.text
    receipt_id = response.json()["id"]
    for position, total in enumerate(lines, start=1):
        response = client.post(
            f"/receipts/{receipt_id}/items",
            json={
                "position": position,
                "line_type": "discount" if total.startswith("-") else "product",
                "description": f"Line {position}",
                "line_total": total,
            },
        )
        assert response.status_code == 201, response.text
    if split is not None:
        response = client.put(f"/receipts/{receipt_id}/split", json=split)
        assert response.status_code == 200, response.text
    session = household.session
    for user_id, amount in payments:
        session.add(
            ReceiptPayment(
                household_id=household.household_id,
                receipt_id=UUID(receipt_id),
                user_id=user_id,
                amount=Decimal(amount),
            )
        )
    values: dict[str, Any] = {"status": status}
    if status == "approved":
        values["approved_at"] = func.now()
    if status == "voided":
        values["voided_at"] = func.now()
    session.execute(
        update(Receipt).where(Receipt.id == UUID(receipt_id)).values(**values)
    )
    session.flush()
    return receipt_id


def _fixed(**values: tuple[UUID, str]) -> dict[str, Any]:
    return {
        "split_type": "fixed",
        "shares": [{"user_id": str(u), "value": v} for u, v in values.values()],
    }


def _nets(household: IsolatedHousehold) -> dict[str, dict[str, str]]:
    response = household.client.get("/balances")
    assert response.status_code == 200, response.text
    result: dict[str, dict[str, str]] = {}
    for currency in response.json():
        members = {m["user_id"]: m["net"] for m in currency["members"]}
        assert sum(Decimal(net) for net in members.values()) == 0  # R12 invariant
        result[currency["currency"]] = members
    return result


def _settle(
    household: IsolatedHousehold,
    from_user: UUID,
    to_user: UUID,
    amount: str = "18.00",
    **extra: Any,
) -> Any:
    return household.client.post(
        "/settlements",
        json={
            "from_user_id": str(from_user),
            "to_user_id": str(to_user),
            "amount": amount,
            "currency": "EUR",
            **extra,
        },
    )


# R12: balances


def test_whole_bill_split_creates_a_debt(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["10.00", "15.00", "5.00"],
        [(owner, "30.00")],
        split=_fixed(a=(owner, "12.00"), b=(member, "18.00")),
    )

    response = isolated_household.client.get("/balances")

    (eur,) = response.json()
    rows = {m["user_id"]: m for m in eur["members"]}
    assert rows[str(owner)]["paid"] == "30.00"
    assert rows[str(owner)]["consumed"] == "12.00"
    assert rows[str(owner)]["net"] == "18.00"
    assert rows[str(member)]["consumed"] == "18.00"
    assert rows[str(member)]["net"] == "-18.00"


def test_unsplit_receipts_create_no_debts(
    isolated_household: IsolatedHousehold,
) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    _receipt(isolated_household, ["10.00"], [(owner, "6.00"), (member, "4.00")])

    assert _nets(isolated_household) == {
        "EUR": {str(owner): "0.00", str(member): "0.00"}
    }


def test_only_approved_receipts_count(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    split = _fixed(a=(owner, "1.00"), b=(member, "9.00"))
    _receipt(
        isolated_household, ["10.00"], [(owner, "10.00")], split=split, status="draft"
    )
    _receipt(
        isolated_household, ["10.00"], [(owner, "10.00")], split=split, status="voided"
    )

    assert _nets(isolated_household) == {}


def test_balances_are_per_currency(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["4.00"],
        [(owner, "4.00")],
        split={"split_type": "equal", "shares": [{"user_id": str(member)}]},
    )
    _receipt(
        isolated_household,
        ["3.00"],
        [(member, "3.00")],
        split={"split_type": "equal", "shares": [{"user_id": str(owner)}]},
        currency="USD",
    )

    assert _nets(isolated_household) == {
        "EUR": {str(owner): "4.00", str(member): "-4.00"},
        "USD": {str(owner): "-3.00", str(member): "3.00"},
    }


def test_line_splits_discounts_and_two_payers(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id = _receipt(
        isolated_household, ["9.00", "-1.00", "2.00"], [], status="draft"
    )
    items = client.get(f"/receipts/{receipt_id}/items").json()
    for item in items[:2]:
        response = client.put(
            f"/receipts/{receipt_id}/items/{item['id']}/split",
            json={
                "split_type": "equal",
                "shares": [{"user_id": str(owner)}, {"user_id": str(member)}],
            },
        )
        assert response.status_code == 200, response.text
    isolated_household.session.add_all(
        [
            ReceiptPayment(
                household_id=isolated_household.household_id,
                receipt_id=UUID(receipt_id),
                user_id=user_id,
                amount=Decimal(amount),
            )
            for user_id, amount in [(owner, "5.00"), (member, "5.00")]
        ]
    )
    isolated_household.session.execute(
        update(Receipt)
        .where(Receipt.id == UUID(receipt_id))
        .values(status="approved", approved_at=func.now())
    )

    # Shared 8.00 -> 4.00 each; the unsplit 2.00 goes to the payers 1.00 each.
    assert _nets(isolated_household) == {
        "EUR": {str(owner): "0.00", str(member): "0.00"}
    }


# R13-R14: settle-ups


def test_settle_up_clears_the_debt(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["30.00"],
        [(owner, "30.00")],
        split=_fixed(a=(owner, "12.00"), b=(member, "18.00")),
    )
    isolated_household.act_as("member", user_id=member)

    response = _settle(
        isolated_household, member, owner, settled_on="2026-12-05", note="Bank transfer"
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["amount"] == "18.00"
    assert body["created_by_user_id"] == str(member)
    assert body["note"] == "Bank transfer"
    assert _nets(isolated_household) == {
        "EUR": {str(owner): "0.00", str(member): "0.00"}
    }
    rows = isolated_household.client.get("/balances").json()[0]["members"]
    by_user = {m["user_id"]: m for m in rows}
    assert by_user[str(member)]["settlements_sent"] == "18.00"
    assert by_user[str(owner)]["settlements_received"] == "18.00"


def test_settle_ups_are_listed_newest_first(
    isolated_household: IsolatedHousehold,
) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    for day in ("2026-12-01", "2026-12-03", "2026-12-02"):
        assert (
            _settle(isolated_household, owner, member, settled_on=day).status_code
            == 201
        )

    listed = isolated_household.client.get("/settlements").json()

    assert [s["settled_on"] for s in listed] == [
        "2026-12-03",
        "2026-12-02",
        "2026-12-01",
    ]


def test_who_may_record_a_settle_up(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    first = isolated_household.add_member()
    second = isolated_household.add_member()

    isolated_household.act_as("member", user_id=second)
    response = _settle(isolated_household, first, owner)
    assert response.status_code == 403
    assert _settle(isolated_household, second, owner).status_code == 201
    assert _settle(isolated_household, owner, second).status_code == 201

    isolated_household.act_as("owner")
    assert _settle(isolated_household, first, second).status_code == 201


def test_invalid_settle_ups_are_rejected(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()

    assert _settle(isolated_household, owner, owner).status_code == 422
    assert _settle(isolated_household, owner, uuid4()).status_code == 422
    assert _settle(isolated_household, owner, member, amount="0").status_code == 422
    assert _settle(isolated_household, owner, member, amount="-5").status_code == 422
    assert _settle(isolated_household, owner, member, amount="1.005").status_code == 422
    response = isolated_household.client.post(
        "/settlements",
        json={
            "from_user_id": str(owner),
            "to_user_id": str(member),
            "amount": "5",
            "currency": "eur",
        },
    )
    assert response.status_code == 201
    assert response.json()["currency"] == "EUR"


def test_former_members_can_still_settle(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    former = isolated_household.add_member()
    _receipt(
        isolated_household,
        ["10.00"],
        [(owner, "10.00")],
        split={"split_type": "equal", "shares": [{"user_id": str(former)}]},
    )
    isolated_household.session.execute(
        update(HouseholdMember)
        .where(HouseholdMember.user_id == former)
        .values(is_active=False)
    )

    assert _nets(isolated_household)["EUR"][str(former)] == "-10.00"
    assert _settle(isolated_household, former, owner, amount="10.00").status_code == 201
    assert _nets(isolated_household)["EUR"][str(former)] == "0.00"


def test_deleting_settle_ups(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    first = isolated_household.add_member()
    second = isolated_household.add_member()
    isolated_household.act_as("member", user_id=first)
    mine = _settle(isolated_household, first, owner).json()["id"]
    other = _settle(isolated_household, first, owner).json()["id"]

    isolated_household.act_as("member", user_id=second)
    assert client.delete(f"/settlements/{mine}").status_code == 403

    isolated_household.act_as("member", user_id=first)
    assert client.delete(f"/settlements/{mine}").status_code == 204
    assert client.delete(f"/settlements/{mine}").status_code == 404

    isolated_household.act_as("owner")
    assert client.delete(f"/settlements/{other}").status_code == 204
    assert client.get("/settlements").json() == []


# R15: audit


def test_settle_ups_are_audited(isolated_household: IsolatedHousehold) -> None:
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    settlement_id = _settle(isolated_household, owner, member).json()["id"]
    isolated_household.client.delete(f"/settlements/{settlement_id}")

    events = isolated_household.session.execute(
        select(AuditEvent.event_type, AuditEvent.receipt_id, AuditEvent.event_data)
        .where(AuditEvent.settlement_id == UUID(settlement_id))
        .order_by(AuditEvent.sequence_number)
    ).all()

    assert [(e.event_type, e.receipt_id) for e in events] == [
        ("settlement_created", None),
        ("settlement_deleted", None),
    ]
    assert events[1].event_data["amount"] == "18.00"


# R16: household isolation


def test_other_households_settle_ups_are_invisible(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    household = Household(name=f"Other {uuid4().hex[:8]}")
    users = [
        User(
            auth_subject=f"settlement-test:{uuid4()}",
            email=f"{uuid4()}@example.test",
            display_name=f"Other {n}",
        )
        for n in range(2)
    ]
    session.add_all([household, *users])
    session.flush()
    session.add_all(
        HouseholdMember(household_id=household.id, user_id=user.id, role="owner")
        for user in users
    )
    session.flush()
    foreign = Settlement(
        household_id=household.id,
        from_user_id=users[0].id,
        to_user_id=users[1].id,
        amount=Decimal("7.00"),
        currency="EUR",
        settled_on=date(2026, 12, 1),
        created_by_user_id=users[0].id,
    )
    session.add(foreign)
    session.flush()
    client = isolated_household.client

    assert client.get("/settlements").json() == []
    assert _nets(isolated_household) == {}
    assert client.delete(f"/settlements/{foreign.id}").status_code == 404
    assert (
        _settle(isolated_household, isolated_household.user_id, users[0].id).status_code
        == 422
    )


# Household reset removes settle-ups too


def test_reset_deletes_settle_ups(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    member = isolated_household.add_member()
    assert (
        _settle(isolated_household, isolated_household.user_id, member).status_code
        == 201
    )
    preview = client.get("/maintenance/preview").json()
    assert preview["counts"]["settlements"] == 1

    response = client.post(
        "/maintenance/reset", json={"confirmation": preview["confirmation_phrase"]}
    )

    assert response.status_code == 200, response.text
    assert client.get("/settlements").json() == []
