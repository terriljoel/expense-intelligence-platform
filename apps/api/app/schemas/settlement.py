"""Settle-up and balance request/response models (spec R12-R14)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.validators import normalize_currency_code


class SettlementCreate(BaseModel):
    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    currency: str
    settled_on: date = Field(default_factory=date.today)
    note: str | None = Field(default=None, max_length=500)
    # Record it in a linked household's ledger instead of ours (X11).
    ledger_household_id: UUID | None = None

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        return normalize_currency_code(value)

    @field_validator("note")
    @classmethod
    def blank_note_is_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class SettlementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal
    currency: str
    settled_on: date
    note: str | None
    group_id: UUID | None = None  # a settle-up within an expense group
    created_by_user_id: UUID
    created_at: datetime


class MemberBalanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    is_active: bool
    household_name: str | None = None  # a linked person's own household
    paid: Decimal
    consumed: Decimal
    settlements_sent: Decimal
    settlements_received: Decimal
    # Positive: the member is owed money. Nets in a currency sum to 0.00.
    net: Decimal


class CurrencyBalanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    currency: str
    members: list[MemberBalanceResponse]


class CounterpartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    net: Decimal


class LinkedBalanceResponse(BaseModel):
    """Our people in a linked household's ledger (cross-household X10)."""

    model_config = ConfigDict(from_attributes=True)

    household_id: UUID
    household_name: str
    currency: str
    ours: list[MemberBalanceResponse]
    counterparts: list[CounterpartResponse]
    settlements: list[SettlementResponse]
