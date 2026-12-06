"""Characterization tests for /maintenance/reset (audit task 3a).

They pin the current behaviour of the destructive household reset so later
cleanup cannot change it silently. Each test runs in a brand-new household
inside an outer transaction that is rolled back.
"""

from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.core.config import get_settings
from app.db.seed import SeedResult, seed_development_data
from app.db.session import engine, get_db_session
from app.main import app
from app.models import Household, HouseholdMember, IncomeEntry, User

PNG_IMAGE = b"\x89PNG\r\n\x1a\n" + b"maintenance-reset-image"
EMPTY_COUNTS = {
    "receipts": 0,
    "receipt_items": 0,
    "receipt_payments": 0,
    "receipt_captures": 0,
    "income_entries": 0,
    "audit_events": 0,
}


@dataclass(frozen=True)
class ResetContext:
    client: TestClient
    session: Session
    household_id: UUID
    user_id: UUID
    seed: SeedResult
    image_dir: Path
    act_as: Callable[..., None]


@pytest.fixture
def reset_context(tmp_path: Path) -> Generator[ResetContext, None, None]:
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        seed = seed_development_data(session)
        household = Household(name=f"Reset Test {uuid4().hex[:8]}")
        user = User(
            auth_subject=f"maintenance-reset-test:{uuid4()}",
            email=f"{uuid4()}@example.test",
            display_name="Reset Test Owner",
        )
        session.add_all([household, user])
        session.flush()
        session.add(
            HouseholdMember(household_id=household.id, user_id=user.id, role="owner")
        )
        session.flush()

        image_dir = tmp_path / "receipt-images"
        settings = get_settings().model_copy(update={"receipt_image_dir": image_dir})

        def act_as(role: str = "owner", *, is_global_admin: bool = False) -> None:
            principal = CurrentPrincipal(
                user_id=user.id,
                household_id=household.id,
                role=role,
                is_global_admin=is_global_admin,
            )
            app.dependency_overrides[get_current_principal] = lambda: principal

        def override_session() -> Generator[Session, None, None]:
            yield session

        app.dependency_overrides[get_db_session] = override_session
        app.dependency_overrides[get_settings] = lambda: settings
        act_as()
        try:
            with TestClient(app) as client:
                yield ResetContext(
                    client, session, household.id, user.id, seed, image_dir, act_as
                )
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()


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
    reset_context: ResetContext,
) -> None:
    _add_household_data(reset_context.client)

    preview = reset_context.client.get("/maintenance/preview")

    assert preview.status_code == 200
    body = preview.json()
    assert body["confirmation_phrase"] == f"RESET {body['household_name']}"
    assert body["counts"]["receipts"] == 1
    assert body["counts"]["receipt_captures"] == 1
    assert body["counts"]["income_entries"] == 1
    assert body["counts"]["audit_events"] >= 1


def test_wrong_confirmation_is_rejected_and_nothing_is_deleted(
    reset_context: ResetContext,
) -> None:
    client = reset_context.client
    _add_household_data(client)
    before = client.get("/maintenance/preview").json()["counts"]

    response = client.post("/maintenance/reset", json={"confirmation": "RESET wrong"})

    assert response.status_code == 422
    assert response.json() == {"detail": "Confirmation phrase does not match"}
    assert client.get("/maintenance/preview").json()["counts"] == before
    assert len(_stored_images(reset_context.image_dir)) == 1


def test_reset_deletes_transactional_data_and_images_only(
    reset_context: ResetContext,
) -> None:
    client = reset_context.client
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
    assert _stored_images(reset_context.image_dir) == []
    # Merchants are household configuration and survive the reset.
    merchants = client.get("/merchants").json()
    assert [merchant["name"] for merchant in merchants] == ["Reset Market"]


def test_reset_does_not_touch_other_households(reset_context: ResetContext) -> None:
    client = reset_context.client
    session = reset_context.session
    session.add(
        IncomeEntry(
            household_id=reset_context.seed.household_id,
            received_by_user_id=reset_context.seed.user_id,
            source="Other Household Employer",
            income_type="salary",
            received_date=date(2026, 7, 22),
            amount=Decimal("50.00"),
            currency="EUR",
        )
    )
    session.flush()
    other_income = select(func.count()).where(
        IncomeEntry.household_id == reset_context.seed.household_id
    )
    other_before = session.scalar(other_income)
    _add_household_data(client)
    phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]

    assert (
        client.post("/maintenance/reset", json={"confirmation": phrase}).status_code
        == 200
    )

    assert session.scalar(other_income) == other_before


def test_member_cannot_preview_or_reset(reset_context: ResetContext) -> None:
    reset_context.act_as("member")

    preview = reset_context.client.get("/maintenance/preview")
    reset = reset_context.client.post(
        "/maintenance/reset", json={"confirmation": "anything"}
    )

    assert preview.status_code == 403
    assert reset.status_code == 403
    assert reset.json() == {
        "detail": "Household owner or global administrator required"
    }


def test_global_admin_with_member_role_can_reset_current_household(
    reset_context: ResetContext,
) -> None:
    # Current behaviour (audit S5): global admins may reset any household they
    # are a member of, regardless of role. Change deliberately, not by accident.
    client = reset_context.client
    _add_household_data(client)
    phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]
    reset_context.act_as("member", is_global_admin=True)

    response = client.post("/maintenance/reset", json={"confirmation": phrase})

    assert response.status_code == 200
    assert client.get("/maintenance/preview").json()["counts"] == EMPTY_COUNTS
