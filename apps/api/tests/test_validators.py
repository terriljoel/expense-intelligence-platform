"""Characterization: shared email and currency normalisation (audit X5)."""

import pytest
from pydantic import ValidationError

from app.schemas.auth import HouseholdCreateRequest, LoginRequest
from app.schemas.household import HouseholdUpdate
from app.schemas.invitation import InvitationCreate


def _error(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return exc.value.errors()[0]["msg"]


def test_login_email_is_trimmed_and_casefolded() -> None:
    request = LoginRequest(email="  Owner@Example.TEST ", password="x")
    assert request.email == "owner@example.test"
    with pytest.raises(ValidationError) as exc:
        LoginRequest(email="no-at-sign", password="x")
    assert _error(exc) == "Value error, Enter a valid email address"


def test_invitation_email_is_trimmed_and_casefolded() -> None:
    assert InvitationCreate(email=" Member@Example.TEST").email == "member@example.test"
    with pytest.raises(ValidationError) as exc:
        InvitationCreate(email="no-at-sign")
    assert _error(exc) == "Value error, Enter a valid email address"


def test_new_household_currency_is_uppercased() -> None:
    created = HouseholdCreateRequest(name="Home", default_currency="gbp")
    assert created.default_currency == "GBP"
    with pytest.raises(ValidationError) as exc:
        HouseholdCreateRequest(name="Home", default_currency="G1P")
    assert _error(exc) == "Value error, Currency must be a three-letter code"


def test_household_update_currency_is_uppercased_and_nullable() -> None:
    assert HouseholdUpdate(default_currency="usd").default_currency == "USD"
    assert HouseholdUpdate(name="Home", default_currency=None).default_currency is None
    with pytest.raises(ValidationError) as exc:
        HouseholdUpdate(default_currency="U$D")
    assert _error(exc) == "Value error, Currency must be a three-letter code"
