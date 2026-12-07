"""Characterization: each "not found" service error maps to its 404 response.

Pins the HTTP contract while duplicate not-found exception classes are merged
(audit X2): a route that catches the wrong class would answer 500 instead.
"""

from uuid import uuid4

import pytest

RECEIPT = {"purchase_date": "2026-07-22", "currency": "EUR", "stated_total": "8.50"}


@pytest.fixture
def client(isolated_household):
    return isolated_household.client


@pytest.fixture
def receipt_id(client) -> str:
    response = client.post("/receipts", json=RECEIPT)
    assert response.status_code == 201
    return response.json()["id"]


def assert_404(response, detail: str) -> None:
    assert response.status_code == 404
    assert response.json() == {"detail": detail}


def test_receipt_with_unknown_capture(client) -> None:
    response = client.post("/receipts", json={**RECEIPT, "capture_id": str(uuid4())})
    assert_404(response, "Receipt capture not found in this household")


def test_receipt_update_with_unknown_merchant(client, receipt_id) -> None:
    response = client.patch(
        f"/receipts/{receipt_id}", json={"merchant_id": str(uuid4())}
    )
    assert_404(response, "Merchant not found in this household")


def test_missing_receipt_item(client, receipt_id) -> None:
    url = f"/receipts/{receipt_id}/items/{uuid4()}"
    assert_404(client.patch(url, json={"description": "x"}), "Receipt item not found")
    assert_404(client.delete(url), "Receipt item not found")


def test_product_match_for_missing_item(client) -> None:
    response = client.post(f"/receipt-items/{uuid4()}/product-match")
    assert_404(response, "Receipt item not found")


def test_missing_receipt_capture(client) -> None:
    url = f"/receipt-captures/{uuid4()}"
    assert_404(client.get(url), "Receipt capture not found")
    assert_404(client.delete(url), "Receipt capture not found")


def test_update_missing_merchant(client) -> None:
    response = client.patch(f"/merchants/{uuid4()}", json={"name": "Missing"})
    assert_404(response, "Merchant not found")
