"""Household links (specs/cross-household/spec.md X1-X5)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, field_validator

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
