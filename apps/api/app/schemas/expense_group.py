"""Expense groups (specs/groups/spec.md)."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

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
    created_at: datetime
