"""Split endpoints (spec R6-R11, R15; specs/bill-splitting/spec.md)."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.models import (
    AuditEvent,
    Household,
    HouseholdMember,
    Receipt,
    ReceiptItemShare,
    User,
)
from tests.households import IsolatedHousehold


def _receipt(client: TestClient, *line_totals: str) -> tuple[str, list[str]]:
    response = client.post(
        "/receipts",
        json={"purchase_date": "2026-12-01", "currency": "EUR", "stated_total": "0"},
    )
    assert response.status_code == 201, response.text
    receipt_id = response.json()["id"]
    item_ids = [_add_item(client, receipt_id, total) for total in line_totals]
    return receipt_id, item_ids


def _add_item(client: TestClient, receipt_id: str, line_total: str) -> str:
    position = len(client.get(f"/receipts/{receipt_id}/items").json()) + 1
    line_type = "discount" if line_total.startswith("-") else "product"
    response = client.post(
        f"/receipts/{receipt_id}/items",
        json={
            "position": position,
            "line_type": line_type,
            "description": f"Line {position}",
            "line_total": line_total,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _items(client: TestClient, receipt_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/receipts/{receipt_id}/items")
    assert response.status_code == 200
    return response.json()


def _shares(item: dict[str, Any]) -> dict[str, str]:
    return {share["user_id"]: share["amount"] for share in item["shares"]}


def _events(household: IsolatedHousehold, receipt_id: str) -> list[str]:
    return list(
        household.session.scalars(
            select(AuditEvent.event_type)
            .where(AuditEvent.receipt_id == UUID(receipt_id))
            .order_by(AuditEvent.created_at, AuditEvent.id)
        )
    )


def _equal(*users: UUID) -> dict[str, Any]:
    return {"split_type": "equal", "shares": [{"user_id": str(u)} for u in users]}


def _valued(split_type: str, **values: tuple[UUID, str]) -> dict[str, Any]:
    return {
        "split_type": split_type,
        "shares": [{"user_id": str(u), "value": v} for u, v in values.values()],
    }


# Line splits (R1-R3 wired, R6, R8, R9, R11)


def test_member_splits_a_line_equally_and_items_show_it(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    isolated_household.act_as("member", user_id=member)
    receipt_id, (item_id,) = _receipt(client, "10.01")

    response = client.put(
        f"/receipts/{receipt_id}/items/{item_id}/split", json=_equal(owner, member)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["split_type"] == "equal"
    low, high = sorted([owner, member])
    assert _shares(body) == {str(low): "5.01", str(high): "5.00"}
    (item,) = _items(client, receipt_id)
    assert item["split_type"] == "equal"
    assert _shares(item) == _shares(body)


def test_percentage_and_fixed_line_splits(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (item_id,) = _receipt(client, "20.00")
    url = f"/receipts/{receipt_id}/items/{item_id}/split"

    response = client.put(
        url, json=_valued("percentage", a=(owner, "75"), b=(member, "25"))
    )
    assert response.status_code == 200, response.text
    assert _shares(response.json()) == {str(owner): "15.00", str(member): "5.00"}
    assert {s["value"] for s in response.json()["shares"]} == {"75.00", "25.00"}

    response = client.put(
        url, json=_valued("fixed", a=(owner, "12.5"), b=(member, "7.5"))
    )
    assert response.status_code == 200, response.text
    assert _shares(response.json()) == {str(owner): "12.50", str(member): "7.50"}


def test_invalid_line_splits_are_rejected(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (item_id,) = _receipt(client, "10.00")
    url = f"/receipts/{receipt_id}/items/{item_id}/split"

    bad_payloads = [
        _valued("percentage", a=(owner, "60"), b=(member, "30")),
        _valued("fixed", a=(owner, "6.00"), b=(member, "3.00")),
        _equal(owner, owner),
        _equal(),
        _equal(uuid4()),
    ]
    for payload in bad_payloads:
        response = client.put(url, json=payload)
        assert response.status_code == 422, payload
    assert _items(client, receipt_id)[0]["shares"] == []


def test_inactive_and_foreign_users_cannot_be_beneficiaries(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    client = isolated_household.client
    former = isolated_household.add_member()
    session.execute(
        update(HouseholdMember)
        .where(HouseholdMember.user_id == former)
        .values(is_active=False)
    )
    outsider = User(
        auth_subject=f"split-api-test:{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name="Outsider",
    )
    session.add(outsider)
    session.flush()
    receipt_id, (item_id,) = _receipt(client, "10.00")

    for user_id in (former, outsider.id):
        response = client.put(
            f"/receipts/{receipt_id}/items/{item_id}/split",
            json=_equal(isolated_household.user_id, user_id),
        )
        assert response.status_code == 422


def test_clearing_a_line_split_and_audit_trail(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (item_id,) = _receipt(client, "4.00")
    url = f"/receipts/{receipt_id}/items/{item_id}/split"
    assert client.put(url, json=_equal(owner, member)).status_code == 200

    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 204  # idempotent

    (item,) = _items(client, receipt_id)
    assert item["split_type"] is None
    assert item["shares"] == []
    assert _events(isolated_household, receipt_id).count("item_split_set") == 1
    assert _events(isolated_household, receipt_id).count("item_split_cleared") == 1


def test_splits_are_locked_after_the_draft_stage(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    receipt_id, (item_id,) = _receipt(client, "4.00")
    isolated_household.session.execute(
        update(Receipt)
        .where(Receipt.id == UUID(receipt_id))
        .values(status="approved", approved_at=Receipt.created_at)
    )

    for method, url in [
        ("put", f"/receipts/{receipt_id}/items/{item_id}/split"),
        ("delete", f"/receipts/{receipt_id}/items/{item_id}/split"),
        ("put", f"/receipts/{receipt_id}/split"),
        ("delete", f"/receipts/{receipt_id}/split"),
    ]:
        kwargs = {"json": _equal(owner)} if method == "put" else {}
        response = client.request(method.upper(), url, **kwargs)
        assert response.status_code == 409, url
        assert response.json()["detail"] == "Only draft receipts can be edited"


def test_another_households_receipt_is_not_found(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    other_household = Household(name=f"Other {uuid4().hex[:8]}")
    other_user = User(
        auth_subject=f"split-api-test:{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name="Other Owner",
    )
    session.add_all([other_household, other_user])
    session.flush()
    session.add(
        HouseholdMember(
            household_id=other_household.id, user_id=other_user.id, role="owner"
        )
    )
    session.flush()
    receipt = Receipt(
        household_id=other_household.id,
        created_by_user_id=other_user.id,
        purchase_date=date(2026, 12, 1),
        stated_total=Decimal("1.00"),
    )
    session.add(receipt)
    session.flush()

    client = isolated_household.client
    owner = isolated_household.user_id
    _, (own_item,) = _receipt(client, "1.00")
    assert (
        client.put(f"/receipts/{receipt.id}/split", json=_equal(owner)).status_code
        == 404
    )
    assert (
        client.put(
            f"/receipts/{receipt.id}/items/{own_item}/split", json=_equal(owner)
        ).status_code
        == 404
    )


# Line changes (R10)


def test_line_total_change_recomputes_equal_and_clears_fixed(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (equal_id, fixed_id) = _receipt(client, "4.00", "6.00")
    client.put(
        f"/receipts/{receipt_id}/items/{equal_id}/split", json=_equal(owner, member)
    )
    client.put(
        f"/receipts/{receipt_id}/items/{fixed_id}/split",
        json=_valued("fixed", a=(owner, "1.00"), b=(member, "5.00")),
    )

    for item_id in (equal_id, fixed_id):
        response = client.patch(
            f"/receipts/{receipt_id}/items/{item_id}", json={"line_total": "8.00"}
        )
        assert response.status_code == 200, response.text

    items = {item["id"]: item for item in _items(client, receipt_id)}
    assert _shares(items[equal_id]) == {str(owner): "4.00", str(member): "4.00"}
    assert items[fixed_id]["split_type"] is None
    assert items[fixed_id]["shares"] == []
    assert "item_split_cleared" in _events(isolated_household, receipt_id)


def test_deleting_a_line_deletes_its_shares(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    receipt_id, (item_id,) = _receipt(client, "4.00")
    client.put(
        f"/receipts/{receipt_id}/items/{item_id}/split",
        json=_equal(isolated_household.user_id),
    )

    assert client.delete(f"/receipts/{receipt_id}/items/{item_id}").status_code == 204

    remaining = isolated_household.session.scalars(
        select(ReceiptItemShare).where(ReceiptItemShare.receipt_item_id == item_id)
    ).all()
    assert remaining == []


# Whole-bill split (R7, R7a, R10, R11)


def test_whole_bill_fixed_split_against_the_bill_total(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, item_ids = _receipt(client, "10.00", "15.00", "5.00")

    response = client.put(
        f"/receipts/{receipt_id}/split",
        json=_valued("fixed", a=(owner, "12.00"), b=(member, "18.00")),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["split_type"] == "fixed"
    assert {s["user_id"]: (s["value"], s["amount"]) for s in body["shares"]} == {
        str(owner): ("12.00", "12.00"),
        str(member): ("18.00", "18.00"),
    }
    items = _items(client, receipt_id)
    assert [item["split_type"] for item in items] == ["bill"] * 3
    assert [_shares(item)[str(owner)] for item in items] == ["4.00", "6.00", "2.00"]
    receipt = client.get(f"/receipts/{receipt_id}").json()
    assert receipt["split_type"] == "fixed"
    assert {s["user_id"]: s["value"] for s in receipt["bill_split"]} == {
        str(owner): "12.00",
        str(member): "18.00",
    }
    assert "bill_split_set" in _events(isolated_household, receipt_id)


def test_whole_bill_split_replaces_line_splits_and_blocks_them(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (first, second) = _receipt(client, "3.00", "1.00")
    client.put(f"/receipts/{receipt_id}/items/{first}/split", json=_equal(owner))

    assert (
        client.put(
            f"/receipts/{receipt_id}/split", json=_equal(owner, member)
        ).status_code
        == 200
    )
    items = _items(client, receipt_id)
    assert [item["split_type"] for item in items] == ["bill", "bill"]

    for method in ("PUT", "DELETE"):
        response = client.request(
            method,
            f"/receipts/{receipt_id}/items/{second}/split",
            json=_equal(owner) if method == "PUT" else None,
        )
        assert response.status_code == 409
        assert response.json()["detail"] == "Clear the whole-bill split first"


def test_whole_bill_split_follows_line_changes(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, (first,) = _receipt(client, "1.00")
    client.put(f"/receipts/{receipt_id}/split", json=_equal(owner, member))

    second = _add_item(client, receipt_id, "3.00")
    client.patch(f"/receipts/{receipt_id}/items/{first}", json={"line_total": "2.00"})

    items = {item["id"]: item for item in _items(client, receipt_id)}
    assert items[second]["split_type"] == "bill"
    assert _shares(items[second]) == {str(owner): "1.50", str(member): "1.50"}
    assert _shares(items[first]) == {str(owner): "1.00", str(member): "1.00"}


def test_fixed_whole_bill_split_is_cleared_when_the_total_changes(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    receipt_id, _ = _receipt(client, "10.00")
    client.put(
        f"/receipts/{receipt_id}/split",
        json=_valued("fixed", a=(owner, "4.00"), b=(member, "6.00")),
    )

    _add_item(client, receipt_id, "-1.00")

    receipt = client.get(f"/receipts/{receipt_id}").json()
    assert receipt["split_type"] is None
    assert receipt["bill_split"] == []
    assert all(item["shares"] == [] for item in _items(client, receipt_id))
    assert "bill_split_cleared" in _events(isolated_household, receipt_id)


def test_clearing_the_whole_bill_split(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    receipt_id, (item_id,) = _receipt(client, "2.00")
    client.put(f"/receipts/{receipt_id}/split", json=_equal(owner))

    assert client.delete(f"/receipts/{receipt_id}/split").status_code == 204
    assert client.delete(f"/receipts/{receipt_id}/split").status_code == 204

    (item,) = _items(client, receipt_id)
    assert item["split_type"] is None and item["shares"] == []
    assert (
        client.put(
            f"/receipts/{receipt_id}/items/{item_id}/split", json=_equal(owner)
        ).status_code
        == 200
    )
    assert _events(isolated_household, receipt_id).count("bill_split_cleared") == 1


def test_whole_bill_split_needs_lines_and_a_matching_total(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    owner = isolated_household.user_id
    member = isolated_household.add_member()
    empty_id, _ = _receipt(client)
    assert (
        client.put(f"/receipts/{empty_id}/split", json=_equal(owner)).status_code == 422
    )
    receipt_id, _ = _receipt(client, "10.00")
    response = client.put(
        f"/receipts/{receipt_id}/split",
        json=_valued("fixed", a=(owner, "4.00"), b=(member, "5.00")),
    )
    assert response.status_code == 422
    assert client.get(f"/receipts/{receipt_id}").json()["split_type"] is None
