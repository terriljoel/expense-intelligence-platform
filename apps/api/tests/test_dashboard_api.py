"""Characterization tests for /dashboard (audit task 3c).

A fixed March 2026 scenario pins which receipts and income count towards the
dashboard totals and the CSV export. Year and month are always passed
explicitly: the route's defaults are evaluated once at import time (audit F1).
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.api.routes import dashboard as dashboard_routes
from app.main import app
from tests.households import IsolatedHousehold

MARCH = {"year": 2026, "month": 3}


def _payment_method(client: TestClient) -> str:
    response = client.post(
        "/payment-methods",
        json={"name": "Dashboard Card", "method_type": "debit_card"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _receipt(
    client: TestClient,
    *,
    purchase_date: str,
    total: str,
    category: str = "groceries",
    currency: str = "EUR",
    merchant: str | None = None,
    payment_method_id: str | None = None,
) -> str:
    merchant_id = None
    if merchant is not None:
        created = client.post("/merchants", json={"name": merchant})
        assert created.status_code == 201, created.text
        merchant_id = created.json()["id"]
    receipt = client.post(
        "/receipts",
        json={
            "merchant_id": merchant_id,
            "purchase_date": purchase_date,
            "currency": currency,
            "stated_total": total,
            "category": category,
        },
    )
    assert receipt.status_code == 201, receipt.text
    receipt_id = receipt.json()["id"]
    item = client.post(
        f"/receipts/{receipt_id}/items",
        json={
            "position": 1,
            "line_type": "product",
            "description": "Dashboard item",
            "line_total": total,
        },
    )
    assert item.status_code == 201, item.text
    if payment_method_id is not None:
        payment = client.post(
            f"/receipts/{receipt_id}/payments",
            json={"payment_method_id": payment_method_id, "amount": total},
        )
        assert payment.status_code == 201, payment.text
        approval = client.post(f"/receipts/{receipt_id}/approve")
        assert approval.status_code == 200, approval.text
    return receipt_id


@pytest.fixture
def march_household(isolated_household: IsolatedHousehold) -> IsolatedHousehold:
    client = isolated_household.client
    method = _payment_method(client)
    approved = {"payment_method_id": method}
    _receipt(
        client,
        purchase_date="2026-03-02",
        total="10.00",
        merchant="Corner Shop",
        **approved,
    )
    _receipt(
        client,
        purchase_date="2026-03-09",
        total="30.00",
        category="dining",
        merchant="Bistro",
        **approved,
    )
    _receipt(client, purchase_date="2026-02-14", total="20.00", **approved)
    _receipt(client, purchase_date="2026-01-05", total="5.00", **approved)
    _receipt(
        client, purchase_date="2026-03-03", total="7.00", currency="USD", **approved
    )
    _receipt(client, purchase_date="2026-03-04", total="99.00")  # stays draft
    income = client.post(
        "/income",
        json={
            "source": "Dashboard Employer",
            "income_type": "salary",
            "received_date": "2026-03-20",
            "amount": "100.00",
            "currency": "EUR",
            "destination_payment_method_id": None,
        },
    )
    assert income.status_code == 201, income.text

    # An approved receipt in another household must never be counted.
    seed = isolated_household.seed
    app.dependency_overrides[get_current_principal] = lambda: CurrentPrincipal(
        user_id=seed.user_id, household_id=seed.household_id, role="owner"
    )
    _receipt(
        client,
        purchase_date="2026-03-05",
        total="1000.00",
        payment_method_id=str(seed.payment_method_id),
    )
    isolated_household.act_as("owner")
    return isolated_household


def test_dashboard_totals_count_only_approved_household_currency_receipts(
    march_household: IsolatedHousehold,
) -> None:
    response = march_household.client.get("/dashboard", params=MARCH)

    assert response.status_code == 200
    body = response.json()
    assert body["year"] == 2026
    assert body["month"] == 3
    assert body["currency"] == "EUR"
    assert body["month_expense"] == "40.00"
    assert body["previous_month_expense"] == "20.00"
    assert body["month_change_percentage"] == "100.0"
    assert body["month_income"] == "100.00"
    assert body["month_balance"] == "60.00"
    assert body["year_expense"] == "65.00"  # 10 + 30 + 20 + 5
    assert body["receipt_count"] == 2
    assert body["average_receipt"] == "20.00"
    assert body["largest_receipt"] == "30.00"
    assert body["draft_count"] == 1
    assert body["excluded_currency_count"] == 1


def test_dashboard_breakdowns(march_household: IsolatedHousehold) -> None:
    body = march_household.client.get("/dashboard", params=MARCH).json()

    assert body["categories"] == [
        {"category": "dining", "amount": "30.00", "percentage": "75.0"},
        {"category": "groceries", "amount": "10.00", "percentage": "25.0"},
    ]
    assert [
        (m["name"], m["amount"], m["receipt_count"])
        for m in body["top_merchants_month"]
    ] == [
        ("Bistro", "30.00", 1),
        ("Corner Shop", "10.00", 1),
    ]
    trend = body["monthly_trend"]
    assert len(trend) == 12
    assert [(p["expense"], p["income"]) for p in trend[:3]] == [
        ("5.00", "0.00"),
        ("20.00", "0.00"),
        ("40.00", "100.00"),
    ]
    daily = {p["label"]: p["amount"] for p in body["daily_spending"]}
    assert len(daily) == 31
    assert (daily["2"], daily["9"], daily["3"]) == ("10.00", "30.00", "0.00")
    assert [(p["label"], p["amount"]) for p in body["weekly_spending"]] == [
        ("Week 1", "10.00"),
        ("Week 2", "30.00"),
        ("Week 3", "0.00"),
        ("Week 4", "0.00"),
        ("Week 5", "0.00"),
    ]


def test_empty_month_has_zero_totals_and_no_change_percentage(
    march_household: IsolatedHousehold,
) -> None:
    body = march_household.client.get(
        "/dashboard", params={"year": 2025, "month": 6}
    ).json()

    assert body["month_expense"] == "0.00"
    assert body["receipt_count"] == 0
    assert body["month_change_percentage"] is None
    assert body["categories"] == []
    assert body["draft_count"] == 1  # draft count is not limited to the month


def test_csv_export_matches_dashboard(march_household: IsolatedHousehold) -> None:
    response = march_household.client.get("/dashboard/export.csv", params=MARCH)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        'attachment; filename="expense-dashboard-2026-03.csv"'
    )
    lines = response.text.splitlines()
    assert "Currency,EUR" in lines
    assert "Month income,100.00" in lines
    assert "Draft receipt count,1" in lines
    assert "Other-currency receipts excluded,1" in lines


@pytest.mark.parametrize(
    "params",
    [
        {"year": 1999, "month": 1},
        {"year": 2026, "month": 13},
        {"year": 2026, "month": 0},
    ],
)
def test_out_of_range_period_is_rejected(
    isolated_household: IsolatedHousehold, params: dict[str, int]
) -> None:
    assert isolated_household.client.get("/dashboard", params=params).status_code == 422
    assert (
        isolated_household.client.get(
            "/dashboard/export.csv", params=params
        ).status_code
        == 422
    )


class _FrozenDate(date):
    @classmethod
    def today(cls) -> "_FrozenDate":
        return cls(2026, 3, 15)


def test_default_period_is_the_current_month_at_request_time(
    march_household: IsolatedHousehold, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Audit F1: the default must follow the clock per request, not the
    # date on which the server process started.
    monkeypatch.setattr(dashboard_routes, "date", _FrozenDate)
    client = march_household.client

    body = client.get("/dashboard").json()
    export = client.get("/dashboard/export.csv")

    assert (body["year"], body["month"]) == (2026, 3)
    assert body["month_expense"] == "40.00"
    assert export.headers["content-disposition"] == (
        'attachment; filename="expense-dashboard-2026-03.csv"'
    )
