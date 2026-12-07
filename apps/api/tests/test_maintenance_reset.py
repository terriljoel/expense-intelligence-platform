"""Characterization tests for /maintenance/reset (audit task 3a).

They pin the current behaviour of the destructive household reset so later
cleanup cannot change it silently. Each test runs in a brand-new household
inside an outer transaction that is rolled back.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.db.session import SessionLocal
from app.main import app
from app.models import Household, HouseholdMember, IncomeEntry, User
from tests.households import IsolatedHousehold

PNG_IMAGE = b"\x89PNG\r\n\x1a\n" + b"maintenance-reset-image"
EMPTY_COUNTS = {
    "receipts": 0,
    "receipt_items": 0,
    "receipt_payments": 0,
    "receipt_captures": 0,
    "income_entries": 0,
    "settlements": 0,
    "audit_events": 0,
}


def _add_household_data(client: TestClient) -> None:
    income = client.post(
        "/income",
        json={
            "source": "Reset Employer",
            "income_type": "salary",
            "received_date": "2026-07-22",
            "amount": "100.00",
            "currency": "EUR",
            "destination_payment_method_id": None,
        },
    )
    assert income.status_code == 201, income.text
    merchant = client.post("/merchants", json={"name": "Reset Market"})
    assert merchant.status_code == 201, merchant.text
    receipt = client.post(
        "/receipts",
        json={
            "merchant_id": merchant.json()["id"],
            "purchase_date": "2026-07-22",
            "currency": "EUR",
            "stated_total": "9.99",
        },
    )
    assert receipt.status_code == 201, receipt.text
    capture = client.post(
        "/receipt-captures",
        files={"file": ("receipt.png", PNG_IMAGE, "image/png")},
    )
    assert capture.status_code == 201, capture.text


def _stored_images(image_dir: Path) -> list[Path]:
    return [path for path in image_dir.rglob("*") if path.is_file()]


def test_preview_reports_counts_and_exact_confirmation_phrase(
    isolated_household: IsolatedHousehold,
) -> None:
    _add_household_data(isolated_household.client)

    preview = isolated_household.client.get("/maintenance/preview")

    assert preview.status_code == 200
    body = preview.json()
    assert body["confirmation_phrase"] == f"RESET {body['household_name']}"
    assert body["counts"]["receipts"] == 1
    assert body["counts"]["receipt_captures"] == 1
    assert body["counts"]["income_entries"] == 1
    assert body["counts"]["audit_events"] >= 1


def test_wrong_confirmation_is_rejected_and_nothing_is_deleted(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    _add_household_data(client)
    before = client.get("/maintenance/preview").json()["counts"]

    response = client.post("/maintenance/reset", json={"confirmation": "RESET wrong"})

    assert response.status_code == 422
    assert response.json() == {"detail": "Confirmation phrase does not match"}
    assert client.get("/maintenance/preview").json()["counts"] == before
    assert len(_stored_images(isolated_household.image_dir)) == 1


def test_reset_deletes_transactional_data_and_images_only(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    _add_household_data(client)
    preview = client.get("/maintenance/preview").json()

    response = client.post(
        "/maintenance/reset", json={"confirmation": preview["confirmation_phrase"]}
    )

    assert response.status_code == 200
    assert response.json() == {
        "message": "Household transactional data was reset",
        "deleted": preview["counts"],
        "image_objects_deleted": 1,
        "image_objects_not_found": 0,
        "image_delete_failures": 0,
    }
    assert client.get("/maintenance/preview").json()["counts"] == EMPTY_COUNTS
    assert _stored_images(isolated_household.image_dir) == []
    # Merchants are household configuration and survive the reset.
    merchants = client.get("/merchants").json()
    assert [merchant["name"] for merchant in merchants] == ["Reset Market"]


def test_reset_does_not_touch_other_households(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    session = isolated_household.session
    session.add(
        IncomeEntry(
            household_id=isolated_household.seed.household_id,
            received_by_user_id=isolated_household.seed.user_id,
            source="Other Household Employer",
            income_type="salary",
            received_date=date(2026, 7, 22),
            amount=Decimal("50.00"),
            currency="EUR",
        )
    )
    session.flush()
    other_income = select(func.count()).where(
        IncomeEntry.household_id == isolated_household.seed.household_id
    )
    other_before = session.scalar(other_income)
    _add_household_data(client)
    phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]

    assert (
        client.post("/maintenance/reset", json={"confirmation": phrase}).status_code
        == 200
    )

    assert session.scalar(other_income) == other_before


def test_member_cannot_preview_or_reset(isolated_household: IsolatedHousehold) -> None:
    isolated_household.act_as("member")

    preview = isolated_household.client.get("/maintenance/preview")
    reset = isolated_household.client.post(
        "/maintenance/reset", json={"confirmation": "anything"}
    )

    assert preview.status_code == 403
    assert reset.status_code == 403
    assert reset.json() == {
        "detail": "Household owner or global administrator required"
    }


def test_global_admin_with_member_role_can_reset_current_household(
    isolated_household: IsolatedHousehold,
) -> None:
    # Current behaviour (audit S5): global admins may reset any household they
    # are a member of, regardless of role. Change deliberately, not by accident.
    client = isolated_household.client
    _add_household_data(client)
    phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]
    isolated_household.act_as("member", is_global_admin=True)

    response = client.post("/maintenance/reset", json={"confirmation": phrase})

    assert response.status_code == 200
    assert client.get("/maintenance/preview").json()["counts"] == EMPTY_COUNTS


def test_reset_succeeds_through_the_real_request_session() -> None:
    # The other tests swap in a rolled-back session. This one keeps the real
    # get_db_session (SessionLocal.begin()), because reset_household_data
    # commits early on purpose (audit P3). Any database work added after that
    # commit fails at runtime, and only this test would notice.
    with SessionLocal.begin() as session:
        household = Household(name=f"Real Session Reset {uuid4().hex[:8]}")
        user = User(
            auth_subject=f"real-session-reset:{uuid4()}",
            email=f"{uuid4()}@example.test",
            display_name="Real Session Owner",
        )
        session.add_all([household, user])
        session.flush()
        session.add(
            HouseholdMember(household_id=household.id, user_id=user.id, role="owner")
        )
        household_id, user_id = household.id, user.id
    principal = CurrentPrincipal(
        user_id=user_id, household_id=household_id, role="owner"
    )
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        with TestClient(app) as client:
            income = client.post(
                "/income",
                json={
                    "source": "Real Session Employer",
                    "income_type": "salary",
                    "received_date": "2026-07-22",
                    "amount": "1.00",
                    "currency": "EUR",
                },
            )
            assert income.status_code == 201, income.text
            phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]

            reset = client.post("/maintenance/reset", json={"confirmation": phrase})

            assert reset.status_code == 200, reset.text
            assert reset.json()["deleted"]["income_entries"] == 1
            assert client.get("/maintenance/preview").json()["counts"] == EMPTY_COUNTS
    finally:
        with SessionLocal.begin() as session:
            session.execute(
                delete(IncomeEntry).where(IncomeEntry.household_id == household_id)
            )
            session.execute(
                delete(HouseholdMember).where(
                    HouseholdMember.household_id == household_id
                )
            )
            session.execute(delete(Household).where(Household.id == household_id))
            session.execute(delete(User).where(User.id == user_id))
