"""Characterization tests for /recurring-expenses (audit task 3b).

They pin the current HTTP behaviour, including known quirks (audit P1/P2),
so later cleanup cannot change it silently. ``generate-due`` uses the real
current date, so dates here are relative to ``date.today()``.
"""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.models import Receipt, ReceiptItem, RecurringExpense
from tests.households import IsolatedHousehold


def _template(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Gym",
        "category": "subscriptions",
        "amount": "29.90",
        "frequency": "monthly",
        "next_occurrence_date": "2030-01-15",
    }
    payload.update(overrides)
    return payload


def _foreign_template(household: IsolatedHousehold) -> RecurringExpense:
    template = RecurringExpense(
        household_id=household.seed.household_id,
        created_by_user_id=household.seed.user_id,
        name="Other household rent",
        amount=Decimal("500.00"),
        frequency="daily",
        day_of_month=1,
        next_occurrence_date=date.today() - timedelta(days=1),
    )
    household.session.add(template)
    household.session.flush()
    return template


def test_create_defaults_and_list_is_sorted_by_name(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client

    created = client.post("/recurring-expenses", json=_template(name="Rent"))
    client.post("/recurring-expenses", json=_template(name="Gym"))

    assert created.status_code == 201
    body = created.json()
    assert body["day_of_month"] == 15  # defaults to next_occurrence_date.day
    assert body["currency"] == "EUR"
    assert body["is_active"] is True
    assert body["amount"] == "29.90"
    listed = client.get("/recurring-expenses")
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()] == ["Gym", "Rent"]


def test_update_replaces_fields_and_unknown_id_is_404(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    template_id = client.post("/recurring-expenses", json=_template()).json()["id"]

    updated = client.put(
        f"/recurring-expenses/{template_id}",
        json=_template(name="Gym Plus", amount="35.00", day_of_month=1),
    )
    missing = client.put(f"/recurring-expenses/{uuid4()}", json=_template())

    assert updated.status_code == 200
    assert updated.json()["name"] == "Gym Plus"
    assert updated.json()["amount"] == "35.00"
    assert updated.json()["day_of_month"] == 1
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Recurring expense not found"}


def test_other_households_templates_are_hidden_and_protected(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    foreign = _foreign_template(isolated_household)

    listed = client.get("/recurring-expenses").json()
    update = client.put(f"/recurring-expenses/{foreign.id}", json=_template())
    delete = client.delete(f"/recurring-expenses/{foreign.id}")
    generated = client.post("/recurring-expenses/generate-due")

    assert listed == []
    assert update.status_code == 404
    assert delete.status_code == 204  # intended (2026-12-07): idempotent, nothing deleted
    assert generated.json() == {"created": 0}
    isolated_household.session.expire_all()
    assert isolated_household.session.get(RecurringExpense, foreign.id) is not None


def test_delete_removes_template_and_unknown_id_still_returns_204(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    template_id = client.post("/recurring-expenses", json=_template()).json()["id"]

    removed = client.delete(f"/recurring-expenses/{template_id}")
    missing = client.delete(f"/recurring-expenses/{uuid4()}")

    assert removed.status_code == 204
    assert client.get("/recurring-expenses").json() == []
    # Intended (decision 2026-12-07): DELETE is idempotent, so an unknown id is 204.
    assert missing.status_code == 204


def test_generate_due_catches_up_missed_dates_once(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    today = date.today()
    start = today - timedelta(days=2)
    template_id = client.post(
        "/recurring-expenses",
        json=_template(
            name="Coffee",
            amount="3.50",
            frequency="daily",
            next_occurrence_date=start.isoformat(),
        ),
    ).json()["id"]

    first = client.post("/recurring-expenses/generate-due")
    second = client.post("/recurring-expenses/generate-due")

    assert first.status_code == 200
    assert first.json() == {"created": 3}
    assert second.json() == {"created": 0}
    template = client.get("/recurring-expenses").json()[0]
    assert template["next_occurrence_date"] == (today + timedelta(days=1)).isoformat()

    session = isolated_household.session
    receipts = session.scalars(
        select(Receipt)
        .where(Receipt.recurring_template_id == template_id)
        .order_by(Receipt.recurring_occurrence_date)
    ).all()
    assert [r.recurring_occurrence_date for r in receipts] == [
        start,
        start + timedelta(days=1),
        today,
    ]
    assert {r.purchase_date for r in receipts} == {
        r.recurring_occurrence_date for r in receipts
    }
    assert {r.stated_total for r in receipts} == {Decimal("3.50")}
    assert {r.category for r in receipts} == {"subscriptions"}
    assert {r.notes for r in receipts} == {"Recurring: Coffee"}
    assert {r.status for r in receipts} == {"draft"}
    items = session.scalars(
        select(ReceiptItem).where(ReceiptItem.receipt_id == receipts[0].id)
    ).all()
    assert [(i.description, i.line_total) for i in items] == [
        ("Coffee", Decimal("3.50"))
    ]


def test_generate_due_skips_inactive_and_future_templates(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    client.post(
        "/recurring-expenses",
        json=_template(name="Paused", next_occurrence_date=yesterday, is_active=False),
    )
    client.post(
        "/recurring-expenses",
        json=_template(name="Later", next_occurrence_date=tomorrow),
    )

    response = client.post("/recurring-expenses/generate-due")

    assert response.json() == {"created": 0}
