"""Household links (specs/cross-household/spec.md X1-X5)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.schemas.validators import normalize_email


class HouseholdLinkRequest(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        return normalize_email(value)


class HouseholdLinkResponse(BaseModel):
    id: UUID
    direction: str  # "outgoing" (we asked) or "incoming" (we were asked)
    status: str
    other_household_id: UUID | None
    other_household_name: str | None
    invited_email: str | None  # only for our own requests
    requested_by_name: str | None
    created_at: datetime


class SharedPersonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    household_name: str | None
    amount: Decimal


class SharedReceiptResponse(BaseModel):
    """A linked household's receipt we share: summary only (X12)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    household_id: UUID
    household_name: str
    merchant_name: str | None
    purchase_date: date
    category: str
    stated_total: Decimal
    currency: str
    paid_by: list[SharedPersonResponse]
    shares: list[SharedPersonResponse]
