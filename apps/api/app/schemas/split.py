"""Bill-splitting request and response models (spec R1-R11)."""

from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

SplitType = Literal["equal", "percentage", "fixed"]


class SplitShareInput(BaseModel):
    user_id: UUID
    # A percentage or a fixed amount; leave out for an equal split.
    value: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)


class SplitRequest(BaseModel):
    split_type: SplitType
    shares: list[SplitShareInput] = Field(min_length=1)


class _ValueFromInput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    value: Decimal | None = Field(
        default=None, validation_alias=AliasChoices("value", "input_value")
    )


class ItemShareResponse(_ValueFromInput):
    amount: Decimal


class BillSplitInputResponse(_ValueFromInput):
    pass


class BillShareResponse(_ValueFromInput):
    # The member's total across all lines.
    amount: Decimal


class BillSplitResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    split_type: SplitType
    shares: list[BillShareResponse]
