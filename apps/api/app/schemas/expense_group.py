"""Expense groups (specs/groups/spec.md)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.receipt import ExpenseCategory
from app.schemas.settlement import SettlementResponse
from app.schemas.validators import normalize_currency_code

GroupKind = Literal["trip", "event", "flat", "other"]


class ExpenseGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: GroupKind = "trip"
    currency: str = "EUR"
    starts_on: date | None = None
    ends_on: date | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name the group")
        return cleaned

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, value: str) -> str:
        return normalize_currency_code(value)


class ExpenseGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: GroupKind | None = None
    starts_on: date | None = None
    ends_on: date | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name the group")
        return cleaned


class GroupPersonAdd(BaseModel):
    user_id: UUID


class GroupPersonResponse(BaseModel):
    user_id: UUID
    display_name: str | None
    household_name: str | None
    role: str
    is_active: bool
    is_manager: bool


class ExpenseGroupResponse(BaseModel):
    id: UUID
    household_id: UUID
    household_name: str
    name: str
    kind: str
    currency: str
    starts_on: date | None
    ends_on: date | None
    status: str
    manager_user_id: UUID
    can_manage: bool
    people: list[GroupPersonResponse]
    my_share_household_id: UUID | None = None  # GR15, my default here
    created_at: datetime


class QuickBillShare(BaseModel):
    user_id: UUID
    value: Decimal | None = None  # percentage or fixed amount; none for equal


class QuickBillCreate(BaseModel):
    """GR4: a bill typed into the group, recorded in the acting household."""

    description: str = Field(min_length=1, max_length=200)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    purchase_date: date
    category: ExpenseCategory = "other"
    payer_user_id: UUID
    payment_method_id: UUID | None = None
    split_type: Literal["equal", "percentage", "fixed"] = "equal"
    shares: list[QuickBillShare] = Field(min_length=1)
    # GR14: someone in several households picks which one records the bill.
    record_in_household_id: UUID | None = None

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Describe the bill")
        return cleaned


class ReceiptGroupUpdate(BaseModel):
    group_id: UUID | None


class ShareHouseholdUpdate(BaseModel):
    """GR15: the household whose dashboard counts my share; null: default."""

    household_id: UUID | None


class BillPersonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    amount: Decimal


class GroupBillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    household_id: UUID
    household_name: str
    is_ours: bool
    status: str
    purchase_date: date
    description: str | None
    category: str
    total: Decimal
    currency: str
    paid_by: list[BillPersonResponse]
    shares: list[BillPersonResponse]
    my_share_household_id: UUID | None = None  # GR15, my own choice


class PersonBalanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    household_name: str | None
    paid: Decimal
    share: Decimal
    sent: Decimal
    received: Decimal
    net: Decimal


class TransferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal


class GroupBalanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    currency: str
    total: Decimal
    people: list[PersonBalanceResponse]
    suggestions: list[TransferResponse]
    settlements: list[SettlementResponse]


class GroupSettlementCreate(BaseModel):
    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    settled_on: date
    note: str | None = Field(default=None, max_length=500)
